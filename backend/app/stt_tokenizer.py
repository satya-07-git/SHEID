"""Multilingual character/Unicode CTC tokenizer and timestamp-aware decoder for SHIELD STT.

Supports English (en), Odia (ory), and Hindi (hi) with CTC blank at index 0.
"""
from __future__ import annotations

import math
import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any, Sequence

STT_LANGUAGES = ('en', 'ory', 'hi')
BLANK_TOKEN = '<blank>'
UNK_TOKEN = '<unk>'
BLANK_ID = 0
UNK_ID = 1

_ASCII_CHARS = " ',-.?!/0123456789abcdefghijklmnopqrstuvwxyz:"
_DEVANAGARI_CHARS = ''.join(chr(cp) for cp in range(0x0900, 0x0980))
_ODIA_CHARS = ''.join(chr(cp) for cp in range(0x0B00, 0x0B80))
_SENTENCE_END_CHARS = frozenset({'.', '?', '!', '।'})


def build_default_vocab() -> list[str]:
    """Build the deterministic multilingual CTC vocabulary (blank=0, unk=1)."""
    vocab = [BLANK_TOKEN, UNK_TOKEN]
    seen = set(vocab)
    for ch in _ASCII_CHARS + _DEVANAGARI_CHARS + _ODIA_CHARS:
        if ch not in seen:
            seen.add(ch)
            vocab.append(ch)
    return vocab


def normalize_transcript(text: str, lang: str | None = None) -> str:
    """Normalize text for CTC training/scoring across English, Odia, and Hindi."""
    cleaned = unicodedata.normalize('NFC', text or '')
    cleaned = re.sub(r'[\x00-\x1f\x7f]+', ' ', cleaned)
    # Lowercase ASCII letters only; Indic scripts have no case.
    cleaned = ''.join(ch.lower() if 'A' <= ch <= 'Z' else ch for ch in cleaned)
    cleaned = re.sub(r'\s+', ' ', cleaned).strip()
    return cleaned


@dataclass
class MultilingualCharTokenizer:
    """Character-level multilingual CTC tokenizer with frame-aligned timestamp decoding."""

    vocab: list[str] = field(default_factory=build_default_vocab)
    languages: tuple[str, ...] = STT_LANGUAGES

    def __post_init__(self) -> None:
        if not self.vocab or self.vocab[0] != BLANK_TOKEN:
            raise ValueError('Vocabulary index 0 must be <blank>.')
        self.token_to_id: dict[str, int] = {tok: idx for idx, tok in enumerate(self.vocab)}
        self.id_to_token: dict[int, str] = {idx: tok for idx, tok in enumerate(self.vocab)}
        self.lang_to_id: dict[str, int] = {lang: idx for idx, lang in enumerate(self.languages)}
        self.id_to_lang: dict[int, str] = {idx: lang for idx, lang in enumerate(self.languages)}

    @property
    def vocab_size(self) -> int:
        return len(self.vocab)

    @property
    def blank_id(self) -> int:
        return BLANK_ID

    @property
    def unk_id(self) -> int:
        return self.token_to_id.get(UNK_TOKEN, UNK_ID)

    def encode(self, text: str, lang: str | None = None) -> list[int]:
        normalized = normalize_transcript(text, lang)
        unk = self.unk_id
        return [self.token_to_id.get(ch, unk) for ch in normalized]

    def decode(self, ids: Sequence[int], *, collapse_repeats: bool = True) -> str:
        out: list[str] = []
        prev: int | None = None
        for idx in ids:
            idx_int = int(idx)
            if collapse_repeats and idx_int == prev:
                continue
            prev = idx_int
            if idx_int == BLANK_ID:
                continue
            tok = self.id_to_token.get(idx_int, '')
            if tok and tok not in (BLANK_TOKEN, UNK_TOKEN):
                out.append(tok)
        return re.sub(r'\s+', ' ', ''.join(out)).strip()

    def language_to_id(self, lang: str | None) -> int:
        if lang in self.lang_to_id:
            return self.lang_to_id[lang]
        return 0

    def to_dict(self) -> dict[str, Any]:
        return {
            'vocab': list(self.vocab),
            'languages': list(self.languages),
        }

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> 'MultilingualCharTokenizer':
        return cls(
            vocab=list(payload['vocab']),
            languages=tuple(payload.get('languages', STT_LANGUAGES)),
        )

    def decode_ctc_with_timestamps(
        self,
        log_probs: Any,
        valid_frames: int,
        frame_duration_s: float,
        *,
        language: str = 'en',
        time_offset_s: float = 0.0,
        beam_width: int = 1,
        pause_split_s: float = 0.65,
    ) -> dict[str, Any]:
        """Decode frame-level log-probabilities into text, word/segment timestamps, and confidence.

        Args:
            log_probs: Array/tensor of shape [T, V] containing log-probabilities.
            valid_frames: Number of valid frames T' to inspect.
            frame_duration_s: Duration in seconds per CTC output frame.
            language: Language code associated with the decoded utterance.
            time_offset_s: Cumulative offset added to all returned timestamps (for streaming).
            beam_width: 1 for greedy decoding, >1 for CTC prefix beam search text refinement.
            pause_split_s: Silence gap between words that starts a new segment.
        """
        rows = _to_float_rows(log_probs, valid_frames)
        if not rows:
            return {
                'text': '',
                'confidence': 0.0,
                'language': language,
                'words': [],
                'segments': [],
            }

        # Frame-level greedy path gives exact time alignments & per-frame confidence.
        emitted_chars: list[dict[str, Any]] = []
        prev_idx: int | None = None
        active_char: dict[str, Any] | None = None
        emitted_frame_probs: list[float] = []

        for frame_idx, frame_log_probs in enumerate(rows):
            best_idx = 0
            best_lp = frame_log_probs[0]
            for idx, lp in enumerate(frame_log_probs[1:], start=1):
                if lp > best_lp:
                    best_lp = lp
                    best_idx = idx
            prob = _safe_exp(best_lp)

            if best_idx == BLANK_ID:
                if active_char is not None:
                    emitted_chars.append(active_char)
                    active_char = None
                prev_idx = BLANK_ID
                continue

            if best_idx == prev_idx and active_char is not None:
                active_char['end_frame'] = frame_idx
                active_char['probs'].append(prob)
                emitted_frame_probs.append(prob)
                continue

            if active_char is not None:
                emitted_chars.append(active_char)
                active_char = None

            tok = self.id_to_token.get(best_idx, '')
            if tok and tok not in (BLANK_TOKEN, UNK_TOKEN):
                active_char = {
                    'char': tok,
                    'start_frame': frame_idx,
                    'end_frame': frame_idx,
                    'probs': [prob],
                }
                emitted_frame_probs.append(prob)
            prev_idx = best_idx

        if active_char is not None:
            emitted_chars.append(active_char)

        words = _group_chars_into_words(emitted_chars, frame_duration_s, time_offset_s)
        greedy_text = ' '.join(w['word'] for w in words).strip()

        if beam_width > 1 and len(rows) > 0:
            beam_text, beam_conf = self._prefix_beam_search(rows, beam_width=beam_width)
            final_text = beam_text or greedy_text
        else:
            beam_conf = None
            final_text = greedy_text

        if emitted_frame_probs:
            utterance_conf = sum(emitted_frame_probs) / len(emitted_frame_probs)
        else:
            utterance_conf = 0.0
        if beam_conf is not None and final_text:
            utterance_conf = round(0.5 * utterance_conf + 0.5 * beam_conf, 4)
        else:
            utterance_conf = round(utterance_conf, 4)

        segments = _group_words_into_segments(
            words,
            language=language,
            pause_split_s=pause_split_s,
            fallback_text=final_text,
            fallback_conf=utterance_conf,
            total_duration_s=len(rows) * frame_duration_s,
            time_offset_s=time_offset_s,
        )

        return {
            'text': final_text,
            'confidence': utterance_conf,
            'language': language,
            'words': words,
            'segments': segments,
        }

    def _prefix_beam_search(self, rows: list[list[float]], beam_width: int = 5) -> tuple[str, float]:
        """CTC prefix beam search over log-probabilities."""
        neg_inf = float('-inf')
        # prefix tuple -> (p_blank_log, p_non_blank_log)
        beam: dict[tuple[int, ...], tuple[float, float]] = {(): (0.0, neg_inf)}

        for frame_lp in rows:
            # Prune per-frame token candidates to top (beam_width * 3) + blank for speed.
            top_tokens = sorted(range(len(frame_lp)), key=lambda i: frame_lp[i], reverse=True)[: max(beam_width * 3, 8)]
            if BLANK_ID not in top_tokens:
                top_tokens.append(BLANK_ID)

            next_beam: dict[tuple[int, ...], tuple[float, float]] = {}

            def _add(prefix: tuple[int, ...], pb_add: float, pnb_add: float) -> None:
                old_b, old_nb = next_beam.get(prefix, (neg_inf, neg_inf))
                next_beam[prefix] = (_logsumexp2(old_b, pb_add), _logsumexp2(old_nb, pnb_add))

            blank_lp = frame_lp[BLANK_ID]
            for prefix, (pb, pnb) in beam.items():
                p_tot = _logsumexp2(pb, pnb)
                _add(prefix, p_tot + blank_lp, neg_inf)

                last_tok = prefix[-1] if prefix else None
                for tok in top_tokens:
                    if tok == BLANK_ID:
                        continue
                    tok_lp = frame_lp[tok]
                    if tok == last_tok:
                        # Repeated token stays same prefix only via blank; extending needs prior blank.
                        _add(prefix, neg_inf, pnb + tok_lp)
                        _add(prefix + (tok,), neg_inf, pb + tok_lp)
                    else:
                        _add(prefix + (tok,), neg_inf, p_tot + tok_lp)

            ranked = sorted(
                next_beam.items(),
                key=lambda item: _logsumexp2(item[1][0], item[1][1]),
                reverse=True,
            )[:beam_width]
            beam = dict(ranked)

        if not beam:
            return '', 0.0
        best_prefix, (best_b, best_nb) = max(
            beam.items(),
            key=lambda item: _logsumexp2(item[1][0], item[1][1]),
        )
        best_lp = _logsumexp2(best_b, best_nb)
        text = self.decode(best_prefix, collapse_repeats=False)
        avg_prob = _safe_exp(best_lp / max(len(rows), 1))
        return text, round(avg_prob, 4)


def _safe_exp(log_val: float) -> float:
    if log_val <= -60.0:
        return 0.0
    if log_val >= 0.0:
        return 1.0
    return math.exp(log_val)


def _logsumexp2(a: float, b: float) -> float:
    if a == float('-inf'):
        return b
    if b == float('-inf'):
        return a
    if a >= b:
        return a + math.log1p(math.exp(b - a))
    return b + math.log1p(math.exp(a - b))


def _to_float_rows(log_probs: Any, valid_frames: int) -> list[list[float]]:
    if hasattr(log_probs, 'detach'):
        log_probs = log_probs.detach().cpu().tolist()
    elif hasattr(log_probs, 'tolist'):
        log_probs = log_probs.tolist()
    limit = max(0, min(int(valid_frames), len(log_probs)))
    return [[float(v) for v in row] for row in log_probs[:limit]]


def _group_chars_into_words(
    chars: list[dict[str, Any]],
    frame_duration_s: float,
    time_offset_s: float,
) -> list[dict[str, Any]]:
    words: list[dict[str, Any]] = []
    cur_chars: list[str] = []
    cur_probs: list[float] = []
    start_frame: int | None = None
    end_frame: int | None = None

    def flush() -> None:
        nonlocal cur_chars, cur_probs, start_frame, end_frame
        word_text = ''.join(cur_chars).strip()
        if word_text and start_frame is not None and end_frame is not None:
            words.append({
                'word': word_text,
                'start_s': round(time_offset_s + start_frame * frame_duration_s, 3),
                'end_s': round(time_offset_s + (end_frame + 1) * frame_duration_s, 3),
                'confidence': round(sum(cur_probs) / max(len(cur_probs), 1), 4),
            })
        cur_chars = []
        cur_probs = []
        start_frame = None
        end_frame = None

    for item in chars:
        ch = item['char']
        if ch == ' ':
            flush()
            continue
        if start_frame is None:
            start_frame = item['start_frame']
        end_frame = item['end_frame']
        cur_chars.append(ch)
        cur_probs.extend(item['probs'])

    flush()
    return words


def _group_words_into_segments(
    words: list[dict[str, Any]],
    *,
    language: str,
    pause_split_s: float,
    fallback_text: str,
    fallback_conf: float,
    total_duration_s: float,
    time_offset_s: float,
) -> list[dict[str, Any]]:
    if not words:
        if not fallback_text:
            return []
        return [{
            'text': fallback_text,
            'start_s': round(time_offset_s, 3),
            'end_s': round(time_offset_s + max(total_duration_s, 0.0), 3),
            'confidence': fallback_conf,
            'language': language,
        }]

    segments: list[dict[str, Any]] = []
    bucket: list[dict[str, Any]] = []

    def flush_bucket() -> None:
        nonlocal bucket
        if not bucket:
            return
        seg_text = ' '.join(w['word'] for w in bucket).strip()
        seg_conf = sum(w['confidence'] for w in bucket) / len(bucket)
        segments.append({
            'text': seg_text,
            'start_s': bucket[0]['start_s'],
            'end_s': bucket[-1]['end_s'],
            'confidence': round(seg_conf, 4),
            'language': language,
        })
        bucket = []

    for word in words:
        if bucket:
            gap = word['start_s'] - bucket[-1]['end_s']
            ends_sentence = any(bucket[-1]['word'].endswith(p) for p in _SENTENCE_END_CHARS)
            if gap >= pause_split_s or ends_sentence or len(bucket) >= 12:
                flush_bucket()
        bucket.append(word)

    flush_bucket()
    return segments

"""Evaluate ShieldSpeechCTC on a manifest (WER/CER/RTF) or transcribe a single audio file."""
from __future__ import annotations

import argparse
import json
import sys
import time
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.app.stt_audio import TARGET_SAMPLE_RATE, decode_audio_bytes  # noqa: E402
from backend.app.stt_model import load_stt_checkpoint  # noqa: E402
from backend.app.stt_tokenizer import normalize_transcript  # noqa: E402
from scripts.train_stt import compute_wer_cer, load_manifest  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description='Evaluate or run inference with ShieldSpeechCTC.')
    parser.add_argument('--checkpoint', type=Path, default=ROOT / '.runtime/stt/shield_stt_ctc.pt')
    parser.add_argument('--manifest', type=Path, default=None, help='Evaluation JSONL/CSV manifest')
    parser.add_argument('--audio', type=Path, default=None, help='Single audio file to transcribe')
    parser.add_argument('--lang', default='en', choices=['en', 'ory', 'hi', 'auto'])
    parser.add_argument('--beam-width', type=int, default=3)
    args = parser.parse_args(argv)

    import torch

    device = 'cuda' if torch.cuda.is_available() else 'cpu'
    model, tokenizer, meta = load_stt_checkpoint(args.checkpoint, device=device)

    if args.audio is not None:
        raw = args.audio.read_bytes()
        samples, _ = decode_audio_bytes(raw, filename=args.audio.name, target_sr=TARGET_SAMPLE_RATE)
        t0 = time.perf_counter()
        result = model.transcribe_samples(samples, tokenizer, lang=args.lang, beam_width=args.beam_width)
        elapsed = time.perf_counter() - t0
        result['latency_s'] = round(elapsed, 4)
        result['checkpoint_epoch'] = meta.get('epoch')
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0

    if args.manifest is None:
        parser.error('Provide --manifest or --audio.')
        return 2

    rows = load_manifest(args.manifest)
    by_lang_refs: dict[str, list[str]] = defaultdict(list)
    by_lang_hyps: dict[str, list[str]] = defaultdict(list)
    all_refs: list[str] = []
    all_hyps: list[str] = []
    total_audio_s = 0.0
    total_infer_s = 0.0
    confs: list[float] = []

    for row in rows:
        raw = Path(row['audio_path']).read_bytes()
        samples, _ = decode_audio_bytes(raw, filename=row['audio_path'], target_sr=TARGET_SAMPLE_RATE)
        t0 = time.perf_counter()
        pred = model.transcribe_samples(
            samples,
            tokenizer,
            lang=row['language'],
            beam_width=args.beam_width,
        )
        total_infer_s += time.perf_counter() - t0
        total_audio_s += pred['duration_s']
        confs.append(pred['confidence'])

        ref_norm = normalize_transcript(row['text'], lang=row['language'])
        hyp_norm = normalize_transcript(pred['text'], lang=row['language'])
        all_refs.append(ref_norm)
        all_hyps.append(hyp_norm)
        by_lang_refs[row['language']].append(ref_norm)
        by_lang_hyps[row['language']].append(hyp_norm)

    overall_wer, overall_cer = compute_wer_cer(all_refs, all_hyps)
    per_lang = {}
    for lang in sorted(by_lang_refs):
        w, c = compute_wer_cer(by_lang_refs[lang], by_lang_hyps[lang])
        per_lang[lang] = {'count': len(by_lang_refs[lang]), 'wer': w, 'cer': c}

    summary = {
        'samples': len(rows),
        'wer': overall_wer,
        'cer': overall_cer,
        'avg_confidence': round(sum(confs) / max(len(confs), 1), 4),
        'rtf': round(total_infer_s / max(total_audio_s, 1e-6), 4),
        'per_language': per_lang,
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

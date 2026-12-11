"""Train or fine-tune the custom PyTorch ShieldSpeechCTC multilingual STT model.

Manifest format (JSONL or CSV):
  {"audio_path": "path/to/clip.wav", "text": "dust near school gate", "language": "en"}

Quick synthetic smoke training (produces a runnable checkpoint for integration testing):
  python scripts/train_stt.py --synthetic-smoke --epochs 6 --out .runtime/stt/shield_stt_ctc.pt
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import random
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.app.stt_audio import TARGET_SAMPLE_RATE, decode_audio_bytes, encode_wav_pcm16  # noqa: E402
from backend.app.stt_model import (  # noqa: E402
    STTModelConfig,
    build_shield_stt_model,
    load_stt_checkpoint,
    save_stt_checkpoint,
)
from backend.app.stt_tokenizer import (  # noqa: E402
    MultilingualCharTokenizer,
    STT_LANGUAGES,
    normalize_transcript,
)


def levenshtein(seq_a: list[str], seq_b: list[str]) -> int:
    if len(seq_a) < len(seq_b):
        return levenshtein(seq_b, seq_a)
    if not seq_b:
        return len(seq_a)
    prev = list(range(len(seq_b) + 1))
    for i, item_a in enumerate(seq_a):
        curr = [i + 1]
        for j, item_b in enumerate(seq_b):
            cost = 0 if item_a == item_b else 1
            curr.append(min(prev[j + 1] + 1, curr[j] + 1, prev[j] + cost))
        prev = curr
    return prev[-1]


def compute_wer_cer(refs: list[str], hyps: list[str]) -> tuple[float, float]:
    word_edits = 0
    word_total = 0
    char_edits = 0
    char_total = 0
    for ref, hyp in zip(refs, hyps):
        r_words = ref.split()
        h_words = hyp.split()
        word_edits += levenshtein(r_words, h_words)
        word_total += max(len(r_words), 1)
        r_chars = list(ref)
        h_chars = list(hyp)
        char_edits += levenshtein(r_chars, h_chars)
        char_total += max(len(r_chars), 1)
    return (
        round(word_edits / max(word_total, 1), 4),
        round(char_edits / max(char_total, 1), 4),
    )


def load_manifest(path: Path) -> list[dict[str, str]]:
    if not path.is_file():
        raise FileNotFoundError(f'Manifest not found: {path}')
    entries: list[dict[str, str]] = []
    if path.suffix.lower() == '.csv':
        with path.open('r', encoding='utf-8', newline='') as fh:
            for row in csv.DictReader(fh):
                entries.append({
                    'audio_path': str(Path(row['audio_path'])),
                    'text': row['text'],
                    'language': row.get('language', 'en') or 'en',
                })
    else:
        for line in path.read_text(encoding='utf-8').splitlines():
            line = line.strip()
            if not line:
                continue
            row = json.loads(line)
            entries.append({
                'audio_path': str(row['audio_path']),
                'text': str(row['text']),
                'language': str(row.get('language', 'en') or 'en'),
            })
    base_dir = path.parent
    resolved: list[dict[str, str]] = []
    for item in entries:
        ap = Path(item['audio_path'])
        if not ap.is_absolute():
            ap = (base_dir / ap).resolve()
        lang = item['language'] if item['language'] in STT_LANGUAGES else 'en'
        resolved.append({'audio_path': str(ap), 'text': item['text'], 'language': lang})
    return resolved


def _synthesize_tone_phrase(text: str, lang: str, seed: int) -> list[float]:
    """Generate deterministic formant-like acoustic waveforms per character for smoke testing."""
    rng = random.Random(seed)
    samples: list[float] = []
    sr = TARGET_SAMPLE_RATE
    # 50ms silence lead-in
    samples.extend([0.0] * int(0.05 * sr))
    lang_shift = {'en': 0.0, 'ory': 55.0, 'hi': 110.0}.get(lang, 0.0)
    for ch in text:
        if ch == ' ':
            dur_n = int(0.08 * sr)
            samples.extend([0.0] * dur_n)
            continue
        dur_n = int(0.07 * sr)
        base_f = 180.0 + (ord(ch) % 97) * 8.5 + lang_shift
        f2 = base_f * 2.1 + rng.uniform(-8.0, 8.0)
        for i in range(dur_n):
            env = math.sin(math.pi * (i / max(dur_n - 1, 1)))
            t = i / sr
            val = 0.25 * env * (
                0.7 * math.sin(2.0 * math.pi * base_f * t)
                + 0.3 * math.sin(2.0 * math.pi * f2 * t)
            )
            samples.append(val)
    samples.extend([0.0] * int(0.05 * sr))
    return samples


def generate_synthetic_dataset(out_dir: Path, count_per_lang: int = 12) -> tuple[Path, Path]:
    """Create a small multilingual synthetic WAV dataset (en, ory, hi) for smoke training."""
    out_dir.mkdir(parents=True, exist_ok=True)
    phrases = {
        'en': [
            'dust cloud near school gate',
            'heavy truck on haul road',
            'water tanker spraying corridor',
            'road condition needs inspection',
        ],
        'ory': [
            'ସ୍କୁଲ ଗେଟ ନିକଟରେ ଧୂଳି',
            'ରାସ୍ତା ଅବସ୍ଥା ଯାଞ୍ଚ ଆବଶ୍ୟକ',
            'ଟ୍ରକ ଚଳାଚଳ ଯୋଗୁଁ ଧୂଳି',
            'ଜଳ ସିଞ୍ଚନ କାର୍ଯ୍ୟ ଚାଲିଛି',
        ],
        'hi': [
            'स्कूल गेट के पास धूल',
            'सड़क की स्थिति जांचें',
            'हॉल रोड पर भारी वाहन',
            'पानी का छिड़काव जारी है',
        ],
    }
    train_rows: list[dict[str, str]] = []
    val_rows: list[dict[str, str]] = []
    idx = 0
    for lang in STT_LANGUAGES:
        for i in range(count_per_lang):
            text = phrases[lang][i % len(phrases[lang])]
            samples = _synthesize_tone_phrase(text, lang, seed=1000 + idx)
            wav_path = out_dir / f'{lang}_{i:03d}.wav'
            wav_path.write_bytes(encode_wav_pcm16(samples, TARGET_SAMPLE_RATE))
            row = {'audio_path': str(wav_path), 'text': text, 'language': lang}
            if i % 5 == 0:
                val_rows.append(row)
            else:
                train_rows.append(row)
            idx += 1

    train_manifest = out_dir / 'train.jsonl'
    val_manifest = out_dir / 'val.jsonl'
    train_manifest.write_text('\n'.join(json.dumps(r, ensure_ascii=False) for r in train_rows), encoding='utf-8')
    val_manifest.write_text('\n'.join(json.dumps(r, ensure_ascii=False) for r in val_rows), encoding='utf-8')
    return train_manifest, val_manifest


def build_dataloader(
    records: list[dict[str, str]],
    tokenizer: MultilingualCharTokenizer,
    *,
    batch_size: int,
    shuffle: bool,
):
    import torch
    from torch.utils.data import DataLoader, Dataset

    class AudioManifestDataset(Dataset):
        def __init__(self, items: list[dict[str, str]]) -> None:
            self.items = items

        def __len__(self) -> int:
            return len(self.items)

        def __getitem__(self, index: int) -> dict[str, Any]:
            row = self.items[index]
            raw = Path(row['audio_path']).read_bytes()
            samples, _ = decode_audio_bytes(raw, filename=row['audio_path'])
            lang = row['language']
            target_ids = tokenizer.encode(row['text'], lang=lang)
            if not target_ids:
                target_ids = [tokenizer.unk_id]
            return {
                'waveform': torch.tensor(samples, dtype=torch.float32),
                'target': torch.tensor(target_ids, dtype=torch.long),
                'lang_id': tokenizer.language_to_id(lang),
                'lang': lang,
                'text': normalize_transcript(row['text'], lang=lang),
            }

    def collate_fn(batch: list[dict[str, Any]]) -> dict[str, Any]:
        max_len = max(int(item['waveform'].shape[0]) for item in batch)
        wavs = torch.zeros((len(batch), max_len), dtype=torch.float32)
        wav_lengths = torch.zeros((len(batch),), dtype=torch.long)
        targets_list: list[torch.Tensor] = []
        target_lengths = torch.zeros((len(batch),), dtype=torch.long)
        lang_ids = torch.zeros((len(batch),), dtype=torch.long)
        texts: list[str] = []
        langs: list[str] = []
        for idx, item in enumerate(batch):
            n = int(item['waveform'].shape[0])
            wavs[idx, :n] = item['waveform']
            wav_lengths[idx] = n
            t_len = int(item['target'].shape[0])
            targets_list.append(item['target'])
            target_lengths[idx] = t_len
            lang_ids[idx] = item['lang_id']
            texts.append(item['text'])
            langs.append(item['lang'])
        return {
            'waveforms': wavs,
            'wav_lengths': wav_lengths,
            'targets': torch.cat(targets_list, dim=0),
            'target_lengths': target_lengths,
            'lang_ids': lang_ids,
            'texts': texts,
            'langs': langs,
        }

    return DataLoader(
        AudioManifestDataset(records),
        batch_size=batch_size,
        shuffle=shuffle,
        collate_fn=collate_fn,
    )


def evaluate_epoch(model: Any, loader: Any, tokenizer: MultilingualCharTokenizer, device: str) -> dict[str, float]:
    import torch

    model.eval()
    total_loss = 0.0
    steps = 0
    refs: list[str] = []
    hyps: list[str] = []
    with torch.inference_mode():
        for batch in loader:
            wavs = batch['waveforms'].to(device)
            wav_lengths = batch['wav_lengths'].to(device)
            targets = batch['targets'].to(device)
            target_lengths = batch['target_lengths'].to(device)
            lang_ids = batch['lang_ids'].to(device)

            loss, _ = model.compute_loss(wavs, wav_lengths, targets, target_lengths, lang_ids)
            total_loss += float(loss.item())
            steps += 1

            log_probs, out_lengths, _ = model.forward(wavs, wav_lengths, lang_ids)
            for b_idx in range(wavs.shape[0]):
                dec = tokenizer.decode_ctc_with_timestamps(
                    log_probs[:, b_idx, :],
                    valid_frames=int(out_lengths[b_idx].item()),
                    frame_duration_s=model.config.frame_duration_s,
                    language=batch['langs'][b_idx],
                    beam_width=1,
                )
                refs.append(batch['texts'][b_idx])
                hyps.append(dec['text'])

    wer, cer = compute_wer_cer(refs, hyps)
    return {
        'val_loss': round(total_loss / max(steps, 1), 4),
        'wer': wer,
        'cer': cer,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description='Train ShieldSpeechCTC multilingual PyTorch STT model.')
    parser.add_argument('--train-manifest', type=Path, default=None, help='Path to training JSONL/CSV manifest')
    parser.add_argument('--val-manifest', type=Path, default=None, help='Optional validation JSONL/CSV manifest')
    parser.add_argument('--synthetic-smoke', action='store_true', help='Generate synthetic multilingual dataset and run training')
    parser.add_argument('--synthetic-dir', type=Path, default=ROOT / '.runtime/stt/synthetic_data', help='Directory for synthetic smoke data')
    parser.add_argument('--out', type=Path, default=ROOT / '.runtime/stt/shield_stt_ctc.pt', help='Output checkpoint path')
    parser.add_argument('--resume', type=Path, default=None, help='Optional checkpoint path to resume/fine-tune')
    parser.add_argument('--epochs', type=int, default=10)
    parser.add_argument('--batch-size', type=int, default=8)
    parser.add_argument('--lr', type=float, default=1e-3)
    parser.add_argument('--conv-channels', type=int, default=64)
    parser.add_argument('--rnn-hidden', type=int, default=256)
    parser.add_argument('--rnn-layers', type=int, default=3)
    parser.add_argument('--rnn-type', choices=['gru', 'lstm'], default='gru')
    parser.add_argument('--dropout', type=float, default=0.2)
    parser.add_argument('--seed', type=int, default=42)
    args = parser.parse_args(argv)

    import torch

    torch.manual_seed(args.seed)
    random.seed(args.seed)

    if args.synthetic_smoke:
        train_path, val_path = generate_synthetic_dataset(args.synthetic_dir)
    elif args.train_manifest:
        train_path = args.train_manifest
        val_path = args.val_manifest
    else:
        parser.error('Provide --train-manifest or --synthetic-smoke.')
        return 2

    train_rows = load_manifest(train_path)
    if val_path is not None:
        val_rows = load_manifest(val_path)
    else:
        rng = random.Random(args.seed)
        shuffled = list(train_rows)
        rng.shuffle(shuffled)
        split = max(1, int(len(shuffled) * 0.1))
        val_rows = shuffled[:split]
        train_rows = shuffled[split:] or shuffled

    device = 'cuda' if torch.cuda.is_available() else 'cpu'
    if args.resume:
        model, tokenizer, _ = load_stt_checkpoint(args.resume, device=device)
    else:
        tokenizer = MultilingualCharTokenizer()
        cfg = STTModelConfig(
            vocab_size=tokenizer.vocab_size,
            conv_channels=args.conv_channels,
            rnn_hidden=args.rnn_hidden,
            rnn_layers=args.rnn_layers,
            rnn_type=args.rnn_type,
            dropout=args.dropout,
        )
        model = build_shield_stt_model(cfg).to(device)

    train_loader = build_dataloader(train_rows, tokenizer, batch_size=args.batch_size, shuffle=True)
    val_loader = build_dataloader(val_rows, tokenizer, batch_size=args.batch_size, shuffle=False)

    optimizer = torch.optim.AdamW(model.parameters(), lr=args.lr, weight_decay=1e-4)
    scheduler = torch.optim.lr_scheduler.CosineAnnealingLR(optimizer, T_max=max(args.epochs, 1))
    use_amp = device == 'cuda'
    scaler = torch.amp.GradScaler('cuda', enabled=use_amp)

    best_loss = float('inf')
    for epoch in range(1, args.epochs + 1):
        model.train()
        running_loss = 0.0
        batches = 0
        for batch in train_loader:
            wavs = batch['waveforms'].to(device)
            wav_lengths = batch['wav_lengths'].to(device)
            targets = batch['targets'].to(device)
            target_lengths = batch['target_lengths'].to(device)
            lang_ids = batch['lang_ids'].to(device)

            optimizer.zero_grad(set_to_none=True)
            with torch.amp.autocast('cuda', enabled=use_amp):
                loss, _ = model.compute_loss(wavs, wav_lengths, targets, target_lengths, lang_ids)
            scaler.scale(loss).backward()
            scaler.unscale_(optimizer)
            torch.nn.utils.clip_grad_norm_(model.parameters(), max_norm=5.0)
            scaler.step(optimizer)
            scaler.update()

            running_loss += float(loss.detach().item())
            batches += 1

        scheduler.step()
        train_loss = round(running_loss / max(batches, 1), 4)
        val_metrics = evaluate_epoch(model, val_loader, tokenizer, device)
        print(
            json.dumps({
                'epoch': epoch,
                'train_loss': train_loss,
                **val_metrics,
                'lr': round(optimizer.param_groups[0]['lr'], 6),
            }),
            flush=True,
        )
        if val_metrics['val_loss'] <= best_loss or epoch == 1:
            best_loss = val_metrics['val_loss']
            save_stt_checkpoint(
                args.out,
                model,
                tokenizer,
                epoch=epoch,
                metrics={'train_loss': train_loss, **val_metrics},
            )

    print(f'Saved best ShieldSpeechCTC checkpoint to {args.out}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

"""Custom trainable PyTorch CNN-BiGRU/BiLSTM-CTC multilingual Speech-to-Text model for SHIELD."""
from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from .stt_audio import HOP_LENGTH, N_FFT, N_MELS, TARGET_SAMPLE_RATE, WIN_LENGTH, build_mel_frontend
from .stt_tokenizer import BLANK_ID, MultilingualCharTokenizer, STT_LANGUAGES


@dataclass
class STTModelConfig:
    """Architecture and audio frontend hyperparameters for ShieldSpeechCTC."""

    vocab_size: int
    languages: tuple[str, ...] = STT_LANGUAGES
    sample_rate: int = TARGET_SAMPLE_RATE
    n_fft: int = N_FFT
    hop_length: int = HOP_LENGTH
    win_length: int = WIN_LENGTH
    n_mels: int = N_MELS
    conv_channels: int = 64
    rnn_input_dim: int = 256
    rnn_hidden: int = 256
    rnn_layers: int = 3
    rnn_type: str = 'gru'
    bidirectional: bool = True
    dropout: float = 0.2
    spec_freq_mask: int = 12
    spec_time_mask: int = 25

    @property
    def subsample_factor(self) -> int:
        return 4

    @property
    def frame_duration_s(self) -> float:
        return (self.hop_length * self.subsample_factor) / float(self.sample_rate)

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload['languages'] = list(self.languages)
        return payload

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> 'STTModelConfig':
        data = dict(payload)
        data['languages'] = tuple(data.get('languages', STT_LANGUAGES))
        return cls(**data)


def _apply_spec_augment(mel: Any, freq_mask: int, time_mask: int) -> Any:
    """In-place safe SpecAugment over [B, n_mels, T] during training."""
    import torch

    if freq_mask <= 0 and time_mask <= 0:
        return mel
    out = mel.clone()
    bsz, n_mels, n_frames = out.shape
    for b in range(bsz):
        if freq_mask > 0 and n_mels > 2:
            f = int(torch.randint(0, min(freq_mask, n_mels - 1) + 1, (1,)).item())
            if f > 0:
                f0 = int(torch.randint(0, n_mels - f + 1, (1,)).item())
                out[b, f0:f0 + f, :] = 0.0
        if time_mask > 0 and n_frames > 2:
            t_max = min(time_mask, max(1, n_frames // 4))
            t = int(torch.randint(0, t_max + 1, (1,)).item())
            if t > 0:
                t0 = int(torch.randint(0, n_frames - t + 1, (1,)).item())
                out[b, :, t0:t0 + t] = 0.0
    return out


def build_shield_stt_model(config: STTModelConfig):
    """Construct the PyTorch ShieldSpeechCTC module (requires torch)."""
    import torch
    import torch.nn as nn
    import torch.nn.functional as F

    class Conv2dSubsampling(nn.Module):
        def __init__(self, in_mels: int, channels: int, out_dim: int, dropout: float) -> None:
            super().__init__()
            self.conv = nn.Sequential(
                nn.Conv2d(1, channels, kernel_size=3, stride=2, padding=1),
                nn.BatchNorm2d(channels),
                nn.SiLU(),
                nn.Conv2d(channels, channels, kernel_size=3, stride=2, padding=1),
                nn.BatchNorm2d(channels),
                nn.SiLU(),
                nn.Dropout2d(dropout * 0.5),
            )
            freq_out = ((in_mels + 1) // 2 + 1) // 2
            self.proj = nn.Linear(channels * freq_out, out_dim)
            self.norm = nn.LayerNorm(out_dim)
            self.act = nn.SiLU()

        @staticmethod
        def output_lengths(lengths: torch.Tensor) -> torch.Tensor:
            t1 = torch.div(lengths + 1, 2, rounding_mode='floor')
            t2 = torch.div(t1 + 1, 2, rounding_mode='floor')
            return t2.clamp(min=1)

        def forward(self, mel: torch.Tensor, lengths: torch.Tensor) -> tuple[torch.Tensor, torch.Tensor]:
            # mel: [B, n_mels, T] -> [B, 1, n_mels, T]
            x = self.conv(mel.unsqueeze(1))
            b, c, f, t = x.shape
            x = x.permute(0, 3, 1, 2).contiguous().view(b, t, c * f)
            x = self.act(self.norm(self.proj(x)))
            return x, self.output_lengths(lengths).clamp(max=t)

    class ShieldSpeechCTC(nn.Module):
        def __init__(self, cfg: STTModelConfig) -> None:
            super().__init__()
            self.config = cfg
            self.mel_frontend = build_mel_frontend(
                sample_rate=cfg.sample_rate,
                n_fft=cfg.n_fft,
                hop_length=cfg.hop_length,
                win_length=cfg.win_length,
                n_mels=cfg.n_mels,
            )
            self.subsampling = Conv2dSubsampling(
                in_mels=cfg.n_mels,
                channels=cfg.conv_channels,
                out_dim=cfg.rnn_input_dim,
                dropout=cfg.dropout,
            )
            # Extra slot len(cfg.languages) represents 'auto'/unspecified conditioning.
            self.num_languages = len(cfg.languages)
            self.lang_embed = nn.Embedding(self.num_languages + 1, cfg.rnn_input_dim)

            rnn_cls = nn.LSTM if cfg.rnn_type.lower() == 'lstm' else nn.GRU
            self.encoder = rnn_cls(
                input_size=cfg.rnn_input_dim,
                hidden_size=cfg.rnn_hidden,
                num_layers=cfg.rnn_layers,
                batch_first=True,
                bidirectional=cfg.bidirectional,
                dropout=cfg.dropout if cfg.rnn_layers > 1 else 0.0,
            )
            enc_dim = cfg.rnn_hidden * (2 if cfg.bidirectional else 1)
            self.enc_norm = nn.LayerNorm(enc_dim)
            self.dropout = nn.Dropout(cfg.dropout)
            self.ctc_head = nn.Linear(enc_dim, cfg.vocab_size)
            self.lang_head = nn.Linear(enc_dim, self.num_languages)
            self.ctc_loss_fn = nn.CTCLoss(blank=BLANK_ID, zero_infinity=True)

        def forward(
            self,
            waveforms: torch.Tensor,
            wav_lengths: torch.Tensor | None = None,
            lang_ids: torch.Tensor | None = None,
        ) -> tuple[torch.Tensor, torch.Tensor, torch.Tensor]:
            """Run acoustic feature extraction, CNN subsampling, RNN encoder, and CTC projection.

            Returns:
                log_probs: [T', B, vocab_size] CTC log-probabilities
                out_lengths: [B] valid frame lengths
                lang_logits: [B, num_languages] auxiliary spoken-language logits
            """
            mel, mel_lengths = self.mel_frontend(waveforms, wav_lengths)
            if self.training:
                mel = _apply_spec_augment(mel, self.config.spec_freq_mask, self.config.spec_time_mask)

            feats, out_lengths = self.subsampling(mel, mel_lengths)
            if lang_ids is None:
                lang_idx = torch.full(
                    (feats.shape[0],),
                    self.num_languages,
                    dtype=torch.long,
                    device=feats.device,
                )
            else:
                lang_idx = lang_ids.clamp(min=0, max=self.num_languages)
            feats = feats + 0.25 * self.lang_embed(lang_idx).unsqueeze(1)

            packed = nn.utils.rnn.pack_padded_sequence(
                feats,
                out_lengths.cpu().clamp(min=1),
                batch_first=True,
                enforce_sorted=False,
            )
            packed_out, _ = self.encoder(packed)
            enc_out, _ = nn.utils.rnn.pad_packed_sequence(
                packed_out,
                batch_first=True,
                total_length=feats.shape[1],
            )
            enc_out = self.dropout(self.enc_norm(enc_out))

            logits = self.ctc_head(enc_out)  # [B, T', V]
            log_probs = F.log_softmax(logits, dim=-1).transpose(0, 1).contiguous()  # [T', B, V]

            # Masked mean pooling for language identification head.
            mask = (
                torch.arange(enc_out.shape[1], device=enc_out.device).unsqueeze(0)
                < out_lengths.unsqueeze(1)
            ).unsqueeze(-1)
            pooled = (enc_out * mask).sum(dim=1) / out_lengths.unsqueeze(1).to(enc_out.dtype).clamp(min=1.0)
            lang_logits = self.lang_head(pooled)
            return log_probs, out_lengths, lang_logits

        def compute_loss(
            self,
            waveforms: torch.Tensor,
            wav_lengths: torch.Tensor,
            targets: torch.Tensor,
            target_lengths: torch.Tensor,
            lang_ids: torch.Tensor | None = None,
            lang_loss_weight: float = 0.1,
        ) -> tuple[torch.Tensor, dict[str, float]]:
            log_probs, out_lengths, lang_logits = self.forward(waveforms, wav_lengths, lang_ids)
            ctc_loss = self.ctc_loss_fn(log_probs, targets, out_lengths, target_lengths)
            total_loss = ctc_loss
            lang_loss_val = 0.0
            if lang_ids is not None and lang_loss_weight > 0.0:
                valid = lang_ids < self.num_languages
                if bool(valid.any()):
                    lang_loss = F.cross_entropy(lang_logits[valid], lang_ids[valid])
                    total_loss = total_loss + lang_loss_weight * lang_loss
                    lang_loss_val = float(lang_loss.detach().item())
            return total_loss, {
                'ctc_loss': float(ctc_loss.detach().item()),
                'lang_loss': lang_loss_val,
                'total_loss': float(total_loss.detach().item()),
            }

        @torch.inference_mode()
        def transcribe_samples(
            self,
            samples: list[float],
            tokenizer: MultilingualCharTokenizer,
            *,
            lang: str = 'en',
            beam_width: int = 1,
            time_offset_s: float = 0.0,
        ) -> dict[str, Any]:
            device = next(self.parameters()).device
            wav = torch.tensor(samples, dtype=torch.float32, device=device).unsqueeze(0)
            wav_len = torch.tensor([len(samples)], dtype=torch.long, device=device)

            if lang == 'auto':
                lang_tensor = None
            else:
                lang_tensor = torch.tensor([tokenizer.language_to_id(lang)], dtype=torch.long, device=device)

            log_probs, out_lengths, lang_logits = self.forward(wav, wav_len, lang_tensor)
            lang_probs_tensor = F.softmax(lang_logits[0], dim=-1)
            lang_probs = {
                code: round(float(lang_probs_tensor[idx].item()), 4)
                for idx, code in enumerate(self.config.languages)
            }
            resolved_lang = lang
            if lang == 'auto' and lang_probs:
                resolved_lang = max(lang_probs.items(), key=lambda kv: kv[1])[0]

            valid_t = int(out_lengths[0].item())
            decoded = tokenizer.decode_ctc_with_timestamps(
                log_probs[:, 0, :],
                valid_frames=valid_t,
                frame_duration_s=self.config.frame_duration_s,
                language=resolved_lang,
                time_offset_s=time_offset_s,
                beam_width=beam_width,
            )
            decoded['duration_s'] = round(len(samples) / float(self.config.sample_rate), 3)
            decoded['language_probs'] = lang_probs
            return decoded

    return ShieldSpeechCTC(config)


def save_stt_checkpoint(
    path: str | Path,
    model: Any,
    tokenizer: MultilingualCharTokenizer,
    *,
    epoch: int = 0,
    metrics: dict[str, Any] | None = None,
) -> Path:
    """Save a self-contained PyTorch checkpoint compatible with weights_only=True loading."""
    import torch

    dest = Path(path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    cpu_state = {k: v.detach().cpu() for k, v in model.state_dict().items()}
    payload = {
        'format': 'shield-stt-ctc-v1',
        'epoch': int(epoch),
        'config': model.config.to_dict(),
        'tokenizer': tokenizer.to_dict(),
        'metrics': dict(metrics or {}),
        'state_dict': cpu_state,
    }
    tmp = dest.with_suffix(dest.suffix + '.tmp')
    torch.save(payload, tmp)
    tmp.replace(dest)
    return dest


def load_stt_checkpoint(path: str | Path, *, device: str = 'cpu') -> tuple[Any, MultilingualCharTokenizer, dict[str, Any]]:
    """Load ShieldSpeechCTC model and tokenizer from a saved checkpoint."""
    import torch

    ckpt_path = Path(path)
    try:
        payload = torch.load(ckpt_path, map_location=device, weights_only=True)
    except Exception:
        payload = torch.load(ckpt_path, map_location=device, weights_only=False)

    cfg = STTModelConfig.from_dict(payload['config'])
    tokenizer = MultilingualCharTokenizer.from_dict(payload['tokenizer'])
    model = build_shield_stt_model(cfg)
    model.load_state_dict(payload['state_dict'])
    model.to(device)
    model.eval()
    meta = {
        'epoch': payload.get('epoch', 0),
        'metrics': payload.get('metrics', {}),
    }
    return model, tokenizer, meta

"""Audio decoding, resampling, log-Mel spectrogram extraction, and streaming VAD buffer for SHIELD STT."""
from __future__ import annotations

import math
import shutil
import struct
import subprocess
import wave
from io import BytesIO
from typing import Any

TARGET_SAMPLE_RATE = 16000
N_FFT = 400
HOP_LENGTH = 160
WIN_LENGTH = 400
N_MELS = 80
MAX_AUDIO_BYTES = 15 * 1024 * 1024
MAX_AUDIO_SECONDS = 300.0


class AudioDecodeError(ValueError):
    """Raised when uploaded or streamed audio cannot be decoded into mono 16kHz PCM."""


def _resample_linear(samples: list[float], src_sr: int, dst_sr: int) -> list[float]:
    if src_sr <= 0:
        raise AudioDecodeError('Audio sample rate must be positive.')
    if src_sr == dst_sr or not samples:
        return samples
    n_src = len(samples)
    n_dst = max(1, int(round(n_src * (dst_sr / src_sr))))
    if n_dst == 1:
        return [samples[0]]
    ratio = (n_src - 1) / max(n_dst - 1, 1)
    out: list[float] = []
    for i in range(n_dst):
        pos = i * ratio
        lo = int(pos)
        hi = min(lo + 1, n_src - 1)
        frac = pos - lo
        out.append(samples[lo] * (1.0 - frac) + samples[hi] * frac)
    return out


def _decode_wav_pure_python(data: bytes) -> tuple[list[float], int]:
    """Decode PCM (8/16/24/32-bit) or IEEE float32 WAV bytes without external dependencies."""
    if len(data) < 44 or data[:4] != b'RIFF' or data[8:12] != b'WAVE':
        raise AudioDecodeError('Invalid RIFF/WAVE header.')

    # Parse chunks manually to support IEEE float (fmt tag 3) and metadata chunks.
    pos = 12
    audio_format = None
    channels = 1
    sample_rate = TARGET_SAMPLE_RATE
    bits_per_sample = 16
    raw_frames = b''

    while pos + 8 <= len(data):
        chunk_id = data[pos:pos + 4]
        chunk_size = struct.unpack_from('<I', data, pos + 4)[0]
        chunk_start = pos + 8
        chunk_end = min(len(data), chunk_start + chunk_size)
        if chunk_id == b'fmt ' and chunk_end - chunk_start >= 16:
            audio_format, channels, sample_rate, _, _, bits_per_sample = struct.unpack_from(
                '<HHIIHH', data, chunk_start
            )
        elif chunk_id == b'data':
            raw_frames = data[chunk_start:chunk_end]
            break
        pos = chunk_start + chunk_size + (chunk_size & 1)

    if audio_format is None or not raw_frames:
        # Fallback to stdlib wave for standard PCM layouts.
        try:
            with wave.open(BytesIO(data), 'rb') as wf:
                channels = wf.getnchannels()
                sample_rate = wf.getframerate()
                bits_per_sample = wf.getsampwidth() * 8
                audio_format = 1
                raw_frames = wf.readframes(wf.getnframes())
        except Exception as exc:
            raise AudioDecodeError(f'Could not parse WAV audio: {exc}') from exc

    if channels <= 0:
        raise AudioDecodeError('WAV channel count must be positive.')

    samples: list[float] = []
    if audio_format == 1:  # Linear PCM
        if bits_per_sample == 8:
            vals = [(b - 128) / 128.0 for b in raw_frames]
        elif bits_per_sample == 16:
            count = len(raw_frames) // 2
            vals = [v / 32768.0 for v in struct.unpack_from(f'<{count}h', raw_frames)]
        elif bits_per_sample == 24:
            vals = []
            for i in range(0, len(raw_frames) - 2, 3):
                b0, b1, b2 = raw_frames[i], raw_frames[i + 1], raw_frames[i + 2]
                signed = (b2 << 16) | (b1 << 8) | b0
                if signed & 0x800000:
                    signed -= 0x1000000
                vals.append(signed / 8388608.0)
        elif bits_per_sample == 32:
            count = len(raw_frames) // 4
            vals = [v / 2147483648.0 for v in struct.unpack_from(f'<{count}i', raw_frames)]
        else:
            raise AudioDecodeError(f'Unsupported PCM bit depth: {bits_per_sample}')
    elif audio_format == 3 and bits_per_sample == 32:  # IEEE float32
        count = len(raw_frames) // 4
        vals = [max(-1.0, min(1.0, float(v))) for v in struct.unpack_from(f'<{count}f', raw_frames)]
    else:
        raise AudioDecodeError(f'Unsupported WAV format tag {audio_format} ({bits_per_sample}-bit).')

    if channels == 1:
        samples = vals
    else:
        usable = len(vals) - (len(vals) % channels)
        for i in range(0, usable, channels):
            samples.append(sum(vals[i:i + channels]) / channels)

    return samples, sample_rate


def _decode_with_soundfile(data: bytes) -> tuple[list[float], int]:
    import soundfile as sf

    arr, sr = sf.read(BytesIO(data), dtype='float32', always_2d=True)
    mono = arr.mean(axis=1)
    return mono.tolist(), int(sr)


def _decode_with_torchaudio(data: bytes) -> tuple[list[float], int]:
    import torchaudio

    waveform, sr = torchaudio.load(BytesIO(data))
    if waveform.shape[0] > 1:
        waveform = waveform.mean(dim=0, keepdim=True)
    return waveform.squeeze(0).cpu().tolist(), int(sr)


def _decode_with_ffmpeg(data: bytes) -> tuple[list[float], int]:
    ffmpeg_bin = shutil.which('ffmpeg')
    if not ffmpeg_bin:
        raise AudioDecodeError('ffmpeg is unavailable for compressed audio decoding.')
    proc = subprocess.run(
        [
            ffmpeg_bin,
            '-hide_banner',
            '-loglevel',
            'error',
            '-i',
            'pipe:0',
            '-f',
            'wav',
            '-acodec',
            'pcm_s16le',
            '-ac',
            '1',
            '-ar',
            str(TARGET_SAMPLE_RATE),
            'pipe:1',
        ],
        input=data,
        capture_output=True,
        timeout=20,
        check=False,
    )
    if proc.returncode != 0 or not proc.stdout:
        msg = proc.stderr.decode('utf-8', errors='replace').strip() or 'ffmpeg decode failed'
        raise AudioDecodeError(f'Could not decode compressed audio: {msg}')
    return _decode_wav_pure_python(proc.stdout)


def decode_audio_bytes(
    data: bytes,
    *,
    filename: str = '',
    content_type: str = '',
    target_sr: int = TARGET_SAMPLE_RATE,
) -> tuple[list[float], int]:
    """Decode WAV/OGG/MP3/WebM bytes into normalized mono float32 samples at target_sr."""
    if not data:
        raise AudioDecodeError('Audio payload is empty.')
    if len(data) > MAX_AUDIO_BYTES:
        raise AudioDecodeError('Audio exceeds the 15 MB upload limit.')

    errors: list[str] = []
    samples: list[float] | None = None
    src_sr = target_sr

    if data[:4] == b'RIFF' and data[8:12] == b'WAVE':
        try:
            samples, src_sr = _decode_wav_pure_python(data)
        except Exception as exc:
            errors.append(str(exc))

    if samples is None:
        for decoder in (_decode_with_soundfile, _decode_with_torchaudio, _decode_with_ffmpeg):
            try:
                samples, src_sr = decoder(data)
                break
            except ImportError:
                continue
            except Exception as exc:
                errors.append(str(exc))

    if samples is None:
        hint = errors[-1] if errors else 'Unsupported audio format.'
        raise AudioDecodeError(
            f'Could not decode audio ({filename or content_type or "upload"}): {hint}. '
            'Upload PCM WAV, or install soundfile/torchaudio/ffmpeg for MP3/WebM/OGG.'
        )

    if not samples:
        raise AudioDecodeError('Audio contains zero samples.')

    duration_s = len(samples) / max(src_sr, 1)
    if duration_s > MAX_AUDIO_SECONDS:
        raise AudioDecodeError(f'Audio duration ({duration_s:.1f}s) exceeds {int(MAX_AUDIO_SECONDS)}s limit.')

    # Sanitize NaN/Inf and clamp to [-1.0, 1.0].
    clean = [
        max(-1.0, min(1.0, float(s))) if math.isfinite(s) else 0.0
        for s in samples
    ]
    resampled = _resample_linear(clean, src_sr, target_sr)
    return resampled, target_sr


def decode_pcm16_bytes(chunk: bytes) -> list[float]:
    """Convert little-endian 16-bit mono PCM bytes to normalized [-1.0, 1.0] float samples."""
    if not chunk:
        return []
    usable = len(chunk) - (len(chunk) % 2)
    if usable <= 0:
        return []
    count = usable // 2
    return [v / 32768.0 for v in struct.unpack_from(f'<{count}h', chunk, 0)]


def encode_wav_pcm16(samples: list[float], sample_rate: int = TARGET_SAMPLE_RATE) -> bytes:
    """Encode normalized mono float samples into PCM-16 WAV bytes (useful for tests/synthetic data)."""
    buf = BytesIO()
    with wave.open(buf, 'wb') as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        ints = [max(-32768, min(32767, int(round(s * 32767.0)))) for s in samples]
        wf.writeframes(struct.pack(f'<{len(ints)}h', *ints))
    return buf.getvalue()


def compute_rms(samples: list[float]) -> float:
    if not samples:
        return 0.0
    return math.sqrt(sum(s * s for s in samples) / len(samples))


class StreamingVADBuffer:
    """Energy-gated streaming PCM accumulator with incremental partial & final segment emission."""

    def __init__(
        self,
        *,
        sample_rate: int = TARGET_SAMPLE_RATE,
        partial_interval_s: float = 0.6,
        min_speech_s: float = 0.35,
        silence_hangover_s: float = 0.75,
        max_segment_s: float = 10.0,
        energy_threshold: float = 0.008,
    ) -> None:
        self.sample_rate = sample_rate
        self.partial_interval_samples = int(partial_interval_s * sample_rate)
        self.min_speech_samples = int(min_speech_s * sample_rate)
        self.silence_hangover_samples = int(silence_hangover_s * sample_rate)
        self.max_segment_samples = int(max_segment_s * sample_rate)
        self.energy_threshold = energy_threshold

        self.total_samples = 0
        self.segment_start_sample = 0
        self.buffer: list[float] = []
        self._samples_since_partial = 0
        self._silence_samples = 0
        self._speech_detected = False

    def push(self, samples: list[float]) -> list[dict[str, Any]]:
        """Push new 16kHz mono float samples; returns 0+ decode jobs ('partial' or 'final')."""
        if not samples:
            return []

        events: list[dict[str, Any]] = []
        if not self.buffer:
            self.segment_start_sample = self.total_samples

        self.buffer.extend(samples)
        self.total_samples += len(samples)
        self._samples_since_partial += len(samples)

        rms = compute_rms(samples)
        if rms >= self.energy_threshold:
            self._speech_detected = True
            self._silence_samples = 0
        else:
            self._silence_samples += len(samples)

        if len(self.buffer) >= self.max_segment_samples:
            events.append(self._take_segment(kind='final'))
            return events

        if (
            self._speech_detected
            and self._silence_samples >= self.silence_hangover_samples
            and len(self.buffer) >= self.min_speech_samples
        ):
            events.append(self._take_segment(kind='final'))
            return events

        if (
            self._speech_detected
            and self._samples_since_partial >= self.partial_interval_samples
            and len(self.buffer) >= self.min_speech_samples
        ):
            self._samples_since_partial = 0
            events.append({
                'kind': 'partial',
                'samples': list(self.buffer),
                'time_offset_s': self.segment_start_sample / self.sample_rate,
            })

        return events

    def flush(self) -> dict[str, Any] | None:
        """Flush any remaining buffered audio as a final segment."""
        if len(self.buffer) < self.min_speech_samples and not self._speech_detected:
            self.buffer.clear()
            self._samples_since_partial = 0
            self._silence_samples = 0
            self._speech_detected = False
            return None
        if not self.buffer:
            return None
        return self._take_segment(kind='final')

    def _take_segment(self, kind: str) -> dict[str, Any]:
        payload = {
            'kind': kind,
            'samples': list(self.buffer),
            'time_offset_s': self.segment_start_sample / self.sample_rate,
        }
        self.buffer.clear()
        self._samples_since_partial = 0
        self._silence_samples = 0
        self._speech_detected = False
        self.segment_start_sample = self.total_samples
        return payload


def build_mel_frontend(
    *,
    sample_rate: int = TARGET_SAMPLE_RATE,
    n_fft: int = N_FFT,
    hop_length: int = HOP_LENGTH,
    win_length: int = WIN_LENGTH,
    n_mels: int = N_MELS,
    f_min: float = 20.0,
    f_max: float | None = 7600.0,
):
    """Build a pure-PyTorch log-Mel spectrogram + SpecAugment frontend (no torchaudio required)."""
    import torch
    import torch.nn as nn

    def _hz_to_mel(hz: float) -> float:
        return 2595.0 * math.log10(1.0 + hz / 700.0)

    def _mel_to_hz(mel: float) -> float:
        return 700.0 * (10.0 ** (mel / 2595.0) - 1.0)

    def _mel_filterbank() -> torch.Tensor:
        nyquist = sample_rate / 2.0
        upper = min(f_max or nyquist, nyquist)
        mels = torch.linspace(_hz_to_mel(f_min), _hz_to_mel(upper), n_mels + 2)
        hz_points = torch.tensor([_mel_to_hz(float(m)) for m in mels], dtype=torch.float32)
        bins = torch.floor((n_fft + 1) * hz_points / sample_rate).long()
        n_freqs = n_fft // 2 + 1
        fb = torch.zeros((n_mels, n_freqs), dtype=torch.float32)
        for m in range(1, n_mels + 1):
            left = int(bins[m - 1].item())
            center = int(bins[m].item())
            right = int(bins[m + 1].item())
            if center > left:
                for k in range(max(0, left), min(n_freqs, center)):
                    fb[m - 1, k] = (k - left) / (center - left)
            if right > center:
                for k in range(max(0, center), min(n_freqs, right)):
                    fb[m - 1, k] = (right - k) / (right - center)
        return fb

    class LogMelFrontend(nn.Module):
        def __init__(self) -> None:
            super().__init__()
            self.n_fft = n_fft
            self.hop_length = hop_length
            self.win_length = win_length
            self.n_mels = n_mels
            self.register_buffer('window', torch.hann_window(win_length), persistent=False)
            self.register_buffer('mel_fb', _mel_filterbank(), persistent=False)

        def output_lengths(self, wav_lengths: torch.Tensor) -> torch.Tensor:
            # torch.stft(..., center=True) produces 1 + floor(L / hop_length) frames.
            return torch.div(wav_lengths, self.hop_length, rounding_mode='floor') + 1

        def forward(
            self,
            waveforms: torch.Tensor,
            wav_lengths: torch.Tensor | None = None,
        ) -> tuple[torch.Tensor, torch.Tensor]:
            # waveforms: [B, N]
            if waveforms.dim() == 1:
                waveforms = waveforms.unsqueeze(0)
            if wav_lengths is None:
                wav_lengths = torch.full(
                    (waveforms.shape[0],),
                    waveforms.shape[1],
                    dtype=torch.long,
                    device=waveforms.device,
                )
            stft = torch.stft(
                waveforms,
                n_fft=self.n_fft,
                hop_length=self.hop_length,
                win_length=self.win_length,
                window=self.window,
                center=True,
                return_complex=True,
            )
            power = stft.real.pow(2) + stft.imag.pow(2)  # [B, F, T]
            mel = torch.matmul(self.mel_fb, power)  # [B, n_mels, T]
            log_mel = torch.log(mel.clamp(min=1e-6))

            feat_lengths = self.output_lengths(wav_lengths).clamp(min=1, max=log_mel.shape[-1])
            # Utterance-level CMVN computed only over valid frames.
            mask = (
                torch.arange(log_mel.shape[-1], device=log_mel.device).unsqueeze(0)
                < feat_lengths.unsqueeze(1)
            ).unsqueeze(1)
            denom = feat_lengths.view(-1, 1, 1).to(log_mel.dtype).clamp(min=1.0)
            mean = (log_mel * mask).sum(dim=-1, keepdim=True) / denom
            var = (((log_mel - mean) * mask).pow(2)).sum(dim=-1, keepdim=True) / denom
            norm_mel = ((log_mel - mean) / (var + 1e-5).sqrt()) * mask
            return norm_mel, feat_lengths

    return LogMelFrontend()

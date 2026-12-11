"""Optional, feature-flagged ShieldSpeechCTC STT adapter with lazy loading, idle unload, and streaming."""
from __future__ import annotations

import importlib.util
import os
import sys
import threading
from pathlib import Path
from typing import Any

from .stt_audio import (
    AudioDecodeError,
    StreamingVADBuffer,
    TARGET_SAMPLE_RATE,
    decode_audio_bytes,
    decode_pcm16_bytes,
)
from .stt_model import load_stt_checkpoint
from .stt_tokenizer import STT_LANGUAGES

ROOT = Path(__file__).resolve().parents[2]
ALLOWED_STT_LANGS = (*STT_LANGUAGES, 'auto')
SUPPORTED_AUDIO_FORMATS = ('wav', 'mp3', 'webm', 'ogg')

_lock = threading.Lock()
_model = None
_tokenizer = None
_device: str | None = None
_loaded_path: str | None = None
_unload_timer: threading.Timer | None = None


class STTUnavailableError(RuntimeError):
    """Raised when speech-to-text is disabled, missing dependencies, or missing checkpoint."""


def is_stt_enabled() -> bool:
    return os.environ.get('SHIELD_FLAG_VOICE_DICTATION', '1') == '1'


def model_path() -> Path:
    return Path(os.environ.get('STT_MODEL_PATH', ROOT / '.runtime/stt/shield_stt_ctc.pt'))


def beam_width() -> int:
    return max(1, int(os.environ.get('STT_BEAM_WIDTH', '3')))


def idle_unload_seconds() -> float:
    return float(os.environ.get('STT_IDLE_UNLOAD_SECONDS', '300'))


def _can_import(module_name: str) -> bool:
    if module_name in sys.modules:
        return True
    try:
        return importlib.util.find_spec(module_name) is not None
    except (ValueError, ModuleNotFoundError):
        return False


def _import_torch():
    try:
        import torch
    except ImportError as exc:
        raise STTUnavailableError(f'PyTorch STT runtime is unavailable: {exc}') from exc
    return torch


def _cancel_timer_locked() -> None:
    global _unload_timer
    if _unload_timer is not None:
        _unload_timer.cancel()
        _unload_timer = None


def unload_model() -> None:
    global _model, _tokenizer, _device, _loaded_path
    with _lock:
        _cancel_timer_locked()
        was_cuda = _device == 'cuda'
        _model = None
        _tokenizer = None
        _device = None
        _loaded_path = None
        if was_cuda and _can_import('torch'):
            try:
                import torch
                if torch.cuda.is_available():
                    torch.cuda.empty_cache()
            except Exception:
                pass


def _schedule_unload_locked() -> None:
    global _unload_timer
    _cancel_timer_locked()
    delay = idle_unload_seconds()
    if delay > 0:
        _unload_timer = threading.Timer(delay, unload_model)
        _unload_timer.daemon = True
        _unload_timer.start()


def get_stt_status() -> dict[str, Any]:
    enabled = is_stt_enabled()
    ckpt = model_path()
    ckpt_exists = ckpt.is_file()
    with _lock:
        loaded = _model is not None and _loaded_path == str(ckpt)
        active_device = _device

    base = {
        'enabled': enabled,
        'model_path': str(ckpt),
        'checkpoint_exists': ckpt_exists,
        'device': active_device,
        'loaded': loaded,
        'languages': list(STT_LANGUAGES),
        'streaming_supported': True,
        'supported_formats': list(SUPPORTED_AUDIO_FORMATS),
    }

    if not enabled:
        return {**base, 'engine': 'unavailable', 'reason': 'Voice dictation is disabled by configuration.'}
    if not _can_import('torch'):
        return {**base, 'engine': 'unavailable', 'device': None, 'loaded': False, 'reason': 'Optional STT packages not installed: torch.'}
    if not ckpt_exists:
        return {
            **base,
            'engine': 'unavailable',
            'loaded': False,
            'reason': f'No trained STT checkpoint found at {ckpt}. Train or place shield_stt_ctc.pt first.',
        }

    if not active_device:
        try:
            import torch
            active_device = 'cuda' if torch.cuda.is_available() else 'cpu'
        except Exception:
            active_device = 'cpu'

    return {
        **base,
        'engine': 'shield_ctc',
        'device': active_device,
    }


def _ensure_model_locked(torch_mod):
    global _model, _tokenizer, _device, _loaded_path
    ckpt = model_path()
    ckpt_str = str(ckpt)
    if _model is not None and _tokenizer is not None and _loaded_path == ckpt_str:
        return _model, _tokenizer
    if not ckpt.is_file():
        raise STTUnavailableError(f'No trained STT checkpoint found at {ckpt}. Run scripts/train_stt.py first.')
    dev = 'cuda' if bool(torch_mod.cuda.is_available()) else 'cpu'
    try:
        model, tokenizer, _ = load_stt_checkpoint(ckpt, device=dev)
        _model = model
        _tokenizer = tokenizer
        _device = dev
        _loaded_path = ckpt_str
    except Exception as exc:
        _model = None
        _tokenizer = None
        _device = None
        _loaded_path = None
        raise STTUnavailableError(f'Failed to load ShieldSpeechCTC checkpoint: {exc}') from exc
    return _model, _tokenizer


def transcribe_samples(
    samples: list[float],
    *,
    lang: str = 'en',
    time_offset_s: float = 0.0,
    beam: int | None = None,
) -> dict[str, Any]:
    """Run ShieldSpeechCTC inference on normalized 16kHz mono float samples."""
    if not is_stt_enabled():
        raise STTUnavailableError('Voice dictation is disabled by configuration.')
    if lang not in ALLOWED_STT_LANGS:
        raise ValueError(f'Unsupported STT language: {lang}')
    if not samples:
        raise AudioDecodeError('Audio contains zero samples.')

    torch_mod = _import_torch()
    width = beam if beam is not None else beam_width()

    with _lock:
        model, tokenizer = _ensure_model_locked(torch_mod)
        try:
            result = model.transcribe_samples(
                samples,
                tokenizer,
                lang=lang,
                beam_width=width,
                time_offset_s=time_offset_s,
            )
        except STTUnavailableError:
            raise
        except Exception as exc:
            raise STTUnavailableError(f'Speech transcription failed: {exc}') from exc
        finally:
            _schedule_unload_locked()

    return {
        **result,
        'engine': 'shield_ctc',
    }


def transcribe_audio(
    data: bytes,
    *,
    filename: str = '',
    content_type: str = '',
    lang: str = 'en',
) -> dict[str, Any]:
    """Decode uploaded audio (WAV/MP3/WebM/OGG) and transcribe via ShieldSpeechCTC."""
    if not is_stt_enabled():
        raise STTUnavailableError('Voice dictation is disabled by configuration.')
    if lang not in ALLOWED_STT_LANGS:
        raise ValueError(f'Unsupported STT language: {lang}')
    samples, _ = decode_audio_bytes(
        data,
        filename=filename,
        content_type=content_type,
        target_sr=TARGET_SAMPLE_RATE,
    )
    return transcribe_samples(samples, lang=lang)


class StreamingSTTSession:
    """Stateful real-time streaming STT session for WebSocket PCM16 audio frames."""

    def __init__(self, *, lang: str = 'en') -> None:
        if lang not in ALLOWED_STT_LANGS:
            raise ValueError(f'Unsupported STT language: {lang}')
        self.lang = lang
        self.vad = StreamingVADBuffer(sample_rate=TARGET_SAMPLE_RATE)

    def set_language(self, lang: str) -> None:
        if lang not in ALLOWED_STT_LANGS:
            raise ValueError(f'Unsupported STT language: {lang}')
        self.lang = lang

    def push_pcm16(self, chunk: bytes) -> list[dict[str, Any]]:
        samples = decode_pcm16_bytes(chunk)
        if not samples:
            return []
        jobs = self.vad.push(samples)
        outputs: list[dict[str, Any]] = []
        for job in jobs:
            beam = 1 if job['kind'] == 'partial' else None
            res = transcribe_samples(
                job['samples'],
                lang=self.lang,
                time_offset_s=job['time_offset_s'],
                beam=beam,
            )
            outputs.append({'type': job['kind'], **res})
        return outputs

    def flush(self) -> dict[str, Any] | None:
        job = self.vad.flush()
        if job is None:
            return None
        res = transcribe_samples(
            job['samples'],
            lang=self.lang,
            time_offset_s=job['time_offset_s'],
        )
        return {'type': 'final', **res}

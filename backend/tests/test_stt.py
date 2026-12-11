"""Unit and integration tests for SHEID's custom multilingual PyTorch STT model and endpoints."""
from __future__ import annotations

import importlib.util
import json
import math
import struct
import sys
import types
from pathlib import Path

import pytest

from backend.app import stt
from backend.app.stt_audio import (
    AudioDecodeError,
    StreamingVADBuffer,
    TARGET_SAMPLE_RATE,
    decode_audio_bytes,
    decode_pcm16_bytes,
    encode_wav_pcm16,
)
from backend.app.stt_model import STTModelConfig
from backend.app.stt_tokenizer import BLANK_ID, MultilingualCharTokenizer, STT_LANGUAGES, normalize_transcript

HAS_TORCH = importlib.util.find_spec('torch') is not None


def _make_tone_wav(duration_s: float = 0.6, freq_hz: float = 320.0, sample_rate: int = TARGET_SAMPLE_RATE) -> bytes:
    n = int(duration_s * sample_rate)
    samples = [0.25 * math.sin(2.0 * math.pi * freq_hz * (i / sample_rate)) for i in range(n)]
    return encode_wav_pcm16(samples, sample_rate=sample_rate)


def _install_fake_stt_runtime(monkeypatch, *, cuda: bool = False):
    """Install a lightweight fake torch runtime to test stt.py lifecycle without GPU/weights."""
    calls = {'load': 0, 'transcribe': 0, 'empty_cache': 0, 'langs': []}

    class FakeModel:
        def transcribe_samples(self, samples, tokenizer, *, lang='en', beam_width=1, time_offset_s=0.0):
            calls['transcribe'] += 1
            calls['langs'].append(lang)
            resolved = 'hi' if lang == 'auto' else lang
            dur = round(len(samples) / float(TARGET_SAMPLE_RATE), 3)
            return {
                'text': 'dust near gate',
                'confidence': 0.91,
                'language': resolved,
                'language_probs': {'en': 0.2, 'ory': 0.1, 'hi': 0.7},
                'duration_s': dur,
                'words': [
                    {'word': 'dust', 'start_s': round(time_offset_s + 0.04, 3), 'end_s': round(time_offset_s + 0.24, 3), 'confidence': 0.92},
                    {'word': 'near', 'start_s': round(time_offset_s + 0.28, 3), 'end_s': round(time_offset_s + 0.44, 3), 'confidence': 0.90},
                    {'word': 'gate', 'start_s': round(time_offset_s + 0.48, 3), 'end_s': round(time_offset_s + 0.64, 3), 'confidence': 0.91},
                ],
                'segments': [
                    {
                        'text': 'dust near gate',
                        'start_s': round(time_offset_s + 0.04, 3),
                        'end_s': round(time_offset_s + 0.64, 3),
                        'confidence': 0.91,
                        'language': resolved,
                    }
                ],
            }

    fake_torch = types.ModuleType('torch')
    fake_torch.cuda = types.SimpleNamespace(
        is_available=lambda: cuda,
        empty_cache=lambda: calls.__setitem__('empty_cache', calls['empty_cache'] + 1),
    )

    def fake_loader(path, *, device='cpu'):
        calls['load'] += 1
        return FakeModel(), MultilingualCharTokenizer(), {'epoch': 1}

    monkeypatch.setitem(sys.modules, 'torch', fake_torch)
    monkeypatch.setattr(stt, 'load_stt_checkpoint', fake_loader)
    return calls


@pytest.fixture(autouse=True)
def clean_stt_state(tmp_path, monkeypatch):
    stt.unload_model()
    monkeypatch.setenv('SHIELD_FLAG_VOICE_DICTATION', '1')
    monkeypatch.setenv('STT_MODEL_PATH', str(tmp_path / 'shield_stt_ctc.pt'))
    yield
    stt.unload_model()


def test_multilingual_tokenizer_and_ctc_timestamps():
    tok = MultilingualCharTokenizer()
    assert tok.blank_id == BLANK_ID == 0

    samples = {
        'en': 'Dust cloud near Gate 2!',
        'hi': 'स्कूल गेट के पास धूल।',
        'ory': 'ସ୍କୁଲ ଗେଟ ନିକଟରେ ଧୂଳି।',
    }
    for lang, text in samples.items():
        ids = tok.encode(text, lang=lang)
        assert ids and tok.unk_id not in ids
        decoded = tok.decode(ids, collapse_repeats=False)
        assert decoded == normalize_transcript(text, lang=lang)

    # Construct synthetic log_probs [T=10, V] spelling "hi gate" with blank gaps.
    v = tok.vocab_size
    seq = [
        tok.token_to_id['h'],
        tok.token_to_id['h'],
        tok.token_to_id['i'],
        BLANK_ID,
        tok.token_to_id[' '],
        tok.token_to_id['g'],
        tok.token_to_id['a'],
        tok.token_to_id['t'],
        tok.token_to_id['e'],
        BLANK_ID,
    ]
    rows = []
    for target in seq:
        row = [-8.0] * v
        row[target] = -0.1
        rows.append(row)

    decoded = tok.decode_ctc_with_timestamps(
        rows,
        valid_frames=len(rows),
        frame_duration_s=0.04,
        language='en',
        time_offset_s=1.0,
        beam_width=3,
    )
    assert decoded['text'] == 'hi gate'
    assert decoded['confidence'] > 0.85
    assert len(decoded['words']) == 2
    assert decoded['words'][0]['word'] == 'hi'
    assert decoded['words'][0]['start_s'] == 1.0
    assert decoded['words'][0]['end_s'] == 1.12
    assert decoded['words'][1]['word'] == 'gate'
    assert decoded['words'][1]['start_s'] == 1.2
    assert decoded['words'][1]['end_s'] == 1.36
    assert len(decoded['segments']) == 1
    assert decoded['segments'][0]['start_s'] == 1.0


def test_audio_wav_decode_resample_and_streaming_vad():
    # Encode 8kHz WAV and verify decode resamples cleanly to 16kHz.
    wav_8k = _make_tone_wav(duration_s=0.5, sample_rate=8000)
    samples, sr = decode_audio_bytes(wav_8k, filename='clip.wav')
    assert sr == 16000
    assert 7900 <= len(samples) <= 8100

    with pytest.raises(AudioDecodeError):
        decode_audio_bytes(b'', filename='empty.wav')

    # Streaming VAD emits partial on sustained speech and final on trailing silence.
    vad = StreamingVADBuffer(
        sample_rate=16000,
        partial_interval_s=0.4,
        min_speech_s=0.3,
        silence_hangover_s=0.5,
        energy_threshold=0.01,
    )
    speech_chunk = [0.2 * math.sin(2.0 * math.pi * 300.0 * (i / 16000.0)) for i in range(4000)]
    silence_chunk = [0.0] * 4500

    evts1 = vad.push(speech_chunk)  # 0.25s
    assert evts1 == []
    evts2 = vad.push(speech_chunk)  # 0.50s -> partial
    assert len(evts2) == 1
    assert evts2[0]['kind'] == 'partial'
    assert evts2[0]['time_offset_s'] == 0.0

    vad.push(silence_chunk)  # 0.28s silence
    evts3 = vad.push(silence_chunk)  # 0.56s silence -> final
    assert len(evts3) == 1
    assert evts3[0]['kind'] == 'final'
    assert evts3[0]['time_offset_s'] == 0.0

    # Next utterance retains cumulative time offset.
    vad.push(speech_chunk)
    flushed = vad.flush()
    assert flushed is not None
    assert flushed['time_offset_s'] > 1.0


def test_stt_service_lifecycle_streaming_and_flags(tmp_path, monkeypatch):
    # Missing checkpoint -> unavailable status & STTUnavailableError
    st_missing = stt.get_stt_status()
    assert st_missing['enabled'] is True
    assert st_missing['engine'] == 'unavailable'
    assert st_missing['checkpoint_exists'] is False

    ckpt = tmp_path / 'shield_stt_ctc.pt'
    ckpt.write_bytes(b'placeholder')
    calls = _install_fake_stt_runtime(monkeypatch, cuda=True)
    monkeypatch.setenv('STT_IDLE_UNLOAD_SECONDS', '0.1')

    st_ready = stt.get_stt_status()
    assert st_ready['engine'] == 'shield_ctc'
    assert st_ready['device'] == 'cuda'
    assert st_ready['languages'] == list(STT_LANGUAGES)

    wav = _make_tone_wav(0.6)
    res = stt.transcribe_audio(wav, filename='field.wav', lang='auto')
    assert res['engine'] == 'shield_ctc'
    assert res['text'] == 'dust near gate'
    assert res['language'] == 'hi'
    assert res['confidence'] == 0.91
    assert len(res['words']) == 3
    assert calls['load'] == 1
    assert calls['transcribe'] == 1

    # Streaming session with PCM16 bytes + flush
    session = stt.StreamingSTTSession(lang='ory')
    pcm = struct.pack('<' + 'h' * 8000, *[int(0.2 * 32767 * math.sin(i * 0.1)) for i in range(8000)])
    assert len(decode_pcm16_bytes(pcm)) == 8000
    session.push_pcm16(pcm)
    final_evt = session.flush()
    assert final_evt is not None
    assert final_evt['type'] == 'final'
    assert final_evt['language'] == 'ory'

    # Disabled feature flag blocks transcription
    monkeypatch.setenv('SHIELD_FLAG_VOICE_DICTATION', '0')
    assert stt.get_stt_status()['engine'] == 'unavailable'
    with pytest.raises(stt.STTUnavailableError):
        stt.transcribe_audio(wav, filename='field.wav', lang='en')


@pytest.mark.skipif(not HAS_TORCH, reason='PyTorch is not installed in this environment')
def test_pytorch_model_forward_train_save_and_eval(tmp_path, monkeypatch):
    import torch
    from backend.app.stt_model import build_shield_stt_model, load_stt_checkpoint, save_stt_checkpoint
    from scripts import eval_stt, train_stt

    tok = MultilingualCharTokenizer()
    cfg = STTModelConfig(
        vocab_size=tok.vocab_size,
        conv_channels=16,
        rnn_input_dim=32,
        rnn_hidden=32,
        rnn_layers=2,
        rnn_type='gru',
        dropout=0.1,
    )
    model = build_shield_stt_model(cfg)
    wavs = torch.randn(2, 16000)
    wav_lens = torch.tensor([16000, 12000], dtype=torch.long)
    targets = torch.tensor(tok.encode('dust') + tok.encode('धूल'), dtype=torch.long)
    target_lens = torch.tensor([4, 3], dtype=torch.long)
    lang_ids = torch.tensor([0, 2], dtype=torch.long)

    loss, metrics = model.compute_loss(wavs, wav_lens, targets, target_lens, lang_ids)
    assert torch.isfinite(loss)
    assert metrics['ctc_loss'] > 0.0
    loss.backward()

    ckpt_path = tmp_path / 'model.pt'
    save_stt_checkpoint(ckpt_path, model, tok, epoch=1, metrics=metrics)
    loaded, loaded_tok, meta = load_stt_checkpoint(ckpt_path, device='cpu')
    assert meta['epoch'] == 1
    assert loaded_tok.vocab_size == tok.vocab_size

    out = loaded.transcribe_samples([0.05] * 8000, loaded_tok, lang='auto')
    assert 'text' in out and 'words' in out and 'segments' in out
    assert out['duration_s'] == 0.5

    # End-to-end synthetic training + evaluation CLI smoke run
    synth_dir = tmp_path / 'synth'
    trained_ckpt = tmp_path / 'trained.pt'
    rc = train_stt.main([
        '--synthetic-smoke',
        '--synthetic-dir', str(synth_dir),
        '--out', str(trained_ckpt),
        '--epochs', '2',
        '--batch-size', '4',
        '--conv-channels', '16',
        '--rnn-hidden', '32',
        '--rnn-layers', '1',
    ])
    assert rc == 0
    assert trained_ckpt.is_file()

    assert eval_stt.main([
        '--checkpoint', str(trained_ckpt),
        '--manifest', str(synth_dir / 'val.jsonl'),
    ]) == 0

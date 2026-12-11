"""FastAPI integration tests for SHEID STT REST and WebSocket endpoints (requires SHEID DB/env)."""
from __future__ import annotations

import math
import struct

import pytest

from backend.app import stt
from backend.app.stt_audio import TARGET_SAMPLE_RATE, encode_wav_pcm16
from backend.app.stt_model import STTModelConfig, build_shield_stt_model, save_stt_checkpoint
from backend.app.stt_tokenizer import MultilingualCharTokenizer
from backend.tests.test_m0 import SITE, login


def _make_wav(duration_s: float = 0.6) -> bytes:
    n = int(duration_s * TARGET_SAMPLE_RATE)
    samples = [0.25 * math.sin(2.0 * math.pi * 260.0 * (i / TARGET_SAMPLE_RATE)) for i in range(n)]
    return encode_wav_pcm16(samples, sample_rate=TARGET_SAMPLE_RATE)


def test_stt_endpoints_authz_upload_streaming_and_unavailable(tmp_path, monkeypatch):
    import torch

    ckpt = tmp_path / 'shield_stt_ctc.pt'
    tok = MultilingualCharTokenizer()
    cfg = STTModelConfig(
        vocab_size=tok.vocab_size,
        conv_channels=16,
        rnn_input_dim=32,
        rnn_hidden=32,
        rnn_layers=1,
        dropout=0.0,
    )
    model = build_shield_stt_model(cfg)
    save_stt_checkpoint(ckpt, model, tok, epoch=1)

    stt.unload_model()
    monkeypatch.setenv('SHIELD_FLAG_VOICE_DICTATION', '1')
    monkeypatch.setenv('STT_MODEL_PATH', str(ckpt))

    rep = login('reporter')

    boot = rep.get('/api/v1/bootstrap', params={'site_id': str(SITE)})
    assert boot.status_code == 200
    assert boot.json()['data']['optional_flags']['voice_dictation'] is True
    assert boot.json()['data']['stt_languages'] == ['en', 'ory', 'hi']

    st = rep.get('/api/v1/stt/status')
    assert st.status_code == 200
    assert st.json()['data']['engine'] == 'shield_ctc'
    assert st.json()['data']['checkpoint_exists'] is True

    wav_bytes = _make_wav(0.6)
    res = rep.post(
        '/api/v1/stt/transcribe',
        files={'file': ('observation.wav', wav_bytes, 'audio/wav')},
        data={'lang': 'en'},
    )
    assert res.status_code == 200
    payload = res.json()['data']
    assert payload['engine'] == 'shield_ctc'
    assert payload['language'] == 'en'
    assert 'confidence' in payload
    assert 'words' in payload and 'segments' in payload

    # Invalid audio returns 422 Problem JSON
    bad = rep.post(
        '/api/v1/stt/transcribe',
        files={'file': ('broken.wav', b'not-audio', 'audio/wav')},
        data={'lang': 'en'},
    )
    assert bad.status_code == 422
    assert bad.headers['content-type'].startswith('application/problem+json')

    # WebSocket live streaming endpoint accepts PCM16 frames and returns final on stop
    pcm_chunk = struct.pack(
        '<' + 'h' * 8000,
        *[int(0.2 * 32767 * math.sin(2.0 * math.pi * 240.0 * (i / TARGET_SAMPLE_RATE))) for i in range(8000)],
    )
    with rep.websocket_connect('/api/v1/stt/stream?lang=hi', headers={'Origin': 'http://testserver'}) as ws:
        ready = ws.receive_json()
        assert ready['type'] == 'ready'
        assert ready['language'] == 'hi'
        ws.send_bytes(pcm_chunk)
        ws.send_json({'type': 'stop'})
        events = []
        while True:
            evt = ws.receive_json()
            events.append(evt)
            if evt['type'] == 'done':
                break
        assert any(e['type'] == 'final' and e['language'] == 'hi' for e in events)

    # Disabled flag -> 503 Problem JSON
    monkeypatch.setenv('SHIELD_FLAG_VOICE_DICTATION', '0')
    off = rep.post(
        '/api/v1/stt/transcribe',
        files={'file': ('observation.wav', wav_bytes, 'audio/wav')},
        data={'lang': 'en'},
    )
    assert off.status_code == 503
    assert off.headers['content-type'].startswith('application/problem+json')
    stt.unload_model()

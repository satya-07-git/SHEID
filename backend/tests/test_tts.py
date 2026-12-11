import os
import time
import types
from datetime import datetime, timezone, timedelta
from unittest.mock import MagicMock
import pytest
from backend.app import tts
from backend.tests.test_m0 import SITE, USER, login, post, report, reviewed_assigned


@pytest.fixture(autouse=True)
def clean_tts_state(tmp_path, monkeypatch):
    tts.unload_model()
    monkeypatch.setenv('TTS_CACHE_ROOT', str(tmp_path / 'tts_cache'))
    monkeypatch.setenv('TTS_PROMPT_DIR', str(tmp_path / 'tts_prompts'))
    monkeypatch.setenv('SHIELD_FLAG_VOICE_READOUT', '1')
    yield
    tts.unload_model()


def install_fake_omnivoice(monkeypatch, *, cuda=False):
    calls = {'from_pretrained': 0, 'generate': 0, 'empty_cache': 0, 'kwargs': []}

    class FakeTensor:
        def __init__(self, data):
            self._data = data

        def squeeze(self):
            return self

        def detach(self):
            return self

        def cpu(self):
            return self

        def numpy(self):
            return self._data

    class FakeModel:
        sampling_rate = 24000

        def generate(self, **kwargs):
            calls['generate'] += 1
            calls['kwargs'].append(kwargs)
            return FakeTensor([0.0, 0.1, -0.1, 0.0] * 100)

    class FakeOmniVoice:
        @classmethod
        def from_pretrained(cls, model_id, **kwargs):
            calls['from_pretrained'] += 1
            assert kwargs.get('load_asr') is False
            return FakeModel()

    fake_torch = types.ModuleType('torch')
    fake_torch.float16 = 'float16'
    fake_torch.float32 = 'float32'
    fake_torch.cuda = types.SimpleNamespace(
        is_available=lambda: cuda,
        empty_cache=lambda: calls.__setitem__('empty_cache', calls['empty_cache'] + 1),
    )
    fake_torch.load = lambda *a, **kw: None

    fake_sf = types.ModuleType('soundfile')

    def fake_write(buf, samples, sr, format='OGG', subtype=None):
        buf.write(b'OggS' + (b'\x00' * 64) if format == 'OGG' else b'RIFF' + (b'\x00' * 64))

    fake_sf.write = fake_write

    fake_omni = types.ModuleType('omnivoice')
    fake_omni.OmniVoice = FakeOmniVoice

    monkeypatch.setitem(__import__('sys').modules, 'torch', fake_torch)
    monkeypatch.setitem(__import__('sys').modules, 'soundfile', fake_sf)
    monkeypatch.setitem(__import__('sys').modules, 'omnivoice', fake_omni)
    return calls


def test_tts_normalization_and_speech_builders():
    norm = tts.normalize_spoken_text('AQI check at 250m on 2026-12-06T15:30:00Z: dust_event', 'en')
    assert 'A Q I' in norm
    assert '250 meters' in norm
    assert '2026-12-06 15:30 UTC' in norm
    assert 'dust event' in norm

    s_ory = tts.build_report_speech(
        {'category': 'dust_event', 'landmark_text': 'School Gate', 'observed_at': datetime(2026, 12, 6, 15, 30, tzinfo=timezone.utc), 'case_status': 'under_review', 'media': [{'state': 'ready'}]},
        lang='ory',
    )
    assert 'ରିପୋର୍ଟ ରସିଦ' in s_ory
    assert 'School Gate' in s_ory

    s_hi = tts.build_task_speech(
        {'kind': 'mitigation', 'status': 'assigned', 'action_type': 'road_cleaning_recorded', 'due_at': datetime(2026, 12, 6, 18, 0, tzinfo=timezone.utc), 'instructions': 'Sweep corridor'},
        {'landmark_text': 'Haul Road 2', 'category': 'road_condition'},
        lang='hi',
    )
    assert 'नियत' in s_hi
    assert 'Haul Road 2' in s_hi


def test_tts_cache_hit_lru_eviction_and_idle_unload(monkeypatch):
    calls = install_fake_omnivoice(monkeypatch, cuda=True)
    monkeypatch.setenv('TTS_IDLE_UNLOAD_SECONDS', '0.15')
    monkeypatch.setenv('TTS_CACHE_MAX_BYTES', '150')

    data1, mime1, hit1 = tts.synthesize('First synthetic readout', lang='en')
    assert mime1 == 'audio/ogg'
    assert hit1 is False
    assert calls['generate'] == 1
    assert calls['from_pretrained'] == 1
    assert calls['kwargs'][0]['language'] == 'en'
    assert calls['kwargs'][0]['num_step'] == 16
    assert calls['kwargs'][0]['normalize_text'] is False

    # Identical text+lang hits disk cache without invoking OmniVoice.generate
    data2, mime2, hit2 = tts.synthesize('First synthetic readout', lang='en')
    assert data2 == data1
    assert hit2 is True
    assert calls['generate'] == 1

    # Add two more items exceeding 150 bytes -> LRU evicts oldest
    time.sleep(0.05)
    tts.synthesize('Second synthetic readout', lang='ory')
    time.sleep(0.05)
    tts.synthesize('Third synthetic readout', lang='hi')
    assert calls['kwargs'][-1]['language'] == 'hi'

    cache_files = list(tts.cache_dir().iterdir())
    assert sum(p.stat().st_size for p in cache_files) <= 150

    # Wait for idle unload timer -> model unloaded and cuda empty_cache called
    time.sleep(0.3)
    st = tts.get_voice_status()
    assert st['loaded'] is False
    assert calls['empty_cache'] >= 1


def test_voice_endpoints_authz_cache_csp_and_unavailable(monkeypatch):
    rep, rv, r, t = reviewed_assigned()
    ins = login('inspector')
    calls = install_fake_omnivoice(monkeypatch, cuda=False)

    # Bootstrap exposes voice_readout & voice_languages; CSP allows media-src 'self' blob:
    boot = rep.get('/api/v1/bootstrap', params={'site_id': str(SITE)})
    assert boot.status_code == 200
    assert boot.json()['data']['optional_flags']['voice_readout'] is True
    assert boot.json()['data']['voice_languages'] == ['en', 'ory', 'hi']
    assert "media-src 'self' blob:" in boot.headers['content-security-policy']

    st = rep.get('/api/v1/voice/status')
    assert st.status_code == 200
    assert st.json()['data']['engine'] == 'omnivoice'

    # Scoped report audio: reporter & reviewer allowed; reporter2 / wrongsite / admin denied
    ra1 = rep.get(f"/api/v1/reports/{r['report_id']}/audio", params={'lang': 'en'})
    assert ra1.status_code == 200
    assert ra1.headers['content-type'].startswith('audio/ogg')
    assert ra1.headers['cache-control'] == 'private, no-store'
    assert ra1.headers['x-voice-engine'] == 'omnivoice'
    assert ra1.headers['x-voice-cache'] == 'miss'

    ra2 = rv.get(f"/api/v1/reports/{r['report_id']}/audio", params={'lang': 'en'})
    assert ra2.status_code == 200
    assert ra2.headers['x-voice-cache'] == 'hit'
    assert calls['generate'] == 1

    for bad in ('reporter2', 'wrongsite', 'outsider', 'admin'):
        assert login(bad).get(f"/api/v1/reports/{r['report_id']}/audio").status_code in (403, 404)

    # Scoped task audio: assigned inspector & reviewer allowed; reporter / wrongsite denied
    ta = ins.get(f"/api/v1/tasks/{t['task_id']}/audio", params={'lang': 'ory'})
    assert ta.status_code == 200
    assert rv.get(f"/api/v1/tasks/{t['task_id']}/audio", params={'lang': 'ory'}).status_code == 200
    assert rep.get(f"/api/v1/tasks/{t['task_id']}/audio").status_code == 404
    assert login('wrongsite').get(f"/api/v1/tasks/{t['task_id']}/audio").status_code == 404

    # Scoped case audio: reviewer allowed; reporter / inspector / wrongsite denied
    ca = rv.get(f"/api/v1/cases/{r['case_id']}/audio", params={'lang': 'hi'})
    assert ca.status_code == 200
    assert rep.get(f"/api/v1/cases/{r['case_id']}/audio").status_code == 403
    assert ins.get(f"/api/v1/cases/{r['case_id']}/audio").status_code == 403

    # Unsupported lang rejected with 422
    assert rv.get(f"/api/v1/cases/{r['case_id']}/audio", params={'lang': 'fr'}).status_code == 422

    # Disabled flag -> 503 Problem JSON & unavailable status, core routes unaffected
    monkeypatch.setenv('SHIELD_FLAG_VOICE_READOUT', '0')
    assert rep.get('/api/v1/voice/status').json()['data']['engine'] == 'unavailable'
    off = rv.get(f"/api/v1/cases/{r['case_id']}/audio")
    assert off.status_code == 503
    assert off.headers['content-type'].startswith('application/problem+json')
    assert rv.get(f"/api/v1/cases/{r['case_id']}").status_code == 200

    # Missing runtime dependencies when flag=1 -> 503 Problem JSON
    monkeypatch.setenv('SHIELD_FLAG_VOICE_READOUT', '1')
    monkeypatch.setattr(tts, '_import_runtime', MagicMock(side_effect=tts.TTSUnavailableError('Not installed')))
    unavail = rep.get(f"/api/v1/reports/{r['report_id']}/audio", params={'lang': 'ory'})
    assert unavail.status_code == 503

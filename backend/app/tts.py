"""Optional, feature-flagged OmniVoice TTS adapter with lazy loading, idle VRAM unload, and LRU disk cache."""
import hashlib
import importlib.util
import os
import re
import threading
from io import BytesIO
from pathlib import Path
from .db import ROOT
from .triage import BOUNDARY_NOTICE

VOICE_LANGUAGES = ('en', 'ory', 'hi')
DEFAULT_MODEL_ID = 'k2-fsa/OmniVoice'
MAX_SPEECH_CHARS = 1500

_lock = threading.Lock()
_model = None
_device = None
_unload_timer: threading.Timer | None = None

_LANG_LABELS = {
    'en': {
        'task': 'Assigned {kind} task. Status: {status}. Landmark: {landmark}. Category: {category}. Due: {due}. Instructions: {instructions}.',
        'report': 'Report receipt. Category: {category}. Landmark: {landmark}. Observed: {observed}. Case status: {status}. {extra}{boundary}',
        'case': 'Case summary for {site}. Status: {status}. Category: {category}. Landmark: {landmark}. Priority: {priority}. {extra}{boundary}',
        'action_type': 'Approved action: {action_type}. ',
        'outcome': 'Outcome: {outcome}. ',
        'disposition': 'Disposition: {disposition}. ',
        'media': 'Photos: {media}. ',
        'priority_score': '{band}, score {score}',
        'priority_interval': '{band}, range {smin} to {smax}',
        'priority_needs_review': 'needs review',
    },
    'ory': {
        'task': 'ନିର୍ଦ୍ଧାରିତ {kind} କାର୍ଯ୍ୟ। ସ୍ଥିତି: {status}। ସ୍ଥାନ: {landmark}। ବର୍ଗ: {category}। ସମୟ ସୀମା: {due}। ନିର୍ଦ୍ଦେଶ: {instructions}।',
        'report': 'ରିପୋର୍ଟ ରସିଦ। ବର୍ଗ: {category}। ସ୍ଥାନ: {landmark}। ଦେଖାଯାଇଥିବା ସମୟ: {observed}। କେସ୍ ସ୍ଥିତି: {status}। {extra}{boundary}',
        'case': '{site} କେସ୍ ସାରାଂଶ। ସ୍ଥିତି: {status}। ବର୍ଗ: {category}। ସ୍ଥାନ: {landmark}। ଅଗ୍ରାଧିକାର: {priority}। {extra}{boundary}',
        'action_type': 'ଅନୁମୋଦିତ କାର୍ଯ୍ୟ: {action_type}। ',
        'outcome': 'ଫଳାଫଳ: {outcome}। ',
        'disposition': 'ନିଷ୍ପତ୍ତି: {disposition}। ',
        'media': 'ଫଟୋ: {media}। ',
        'priority_score': '{band}, ସ୍କୋର {score}',
        'priority_interval': '{band}, ସୀମା {smin} ରୁ {smax}',
        'priority_needs_review': 'ସମୀକ୍ଷା ଆବଶ୍ୟକ',
    },
    'hi': {
        'task': 'नियत {kind} कार्य। स्थिति: {status}। स्थान: {landmark}। श्रेणी: {category}। नियत समय: {due}। निर्देश: {instructions}।',
        'report': 'रिपोर्ट रसीद। श्रेणी: {category}। स्थान: {landmark}। अवलोकन समय: {observed}। केस स्थिति: {status}। {extra}{boundary}',
        'case': '{site} केस सारांश। स्थिति: {status}। श्रेणी: {category}। स्थान: {landmark}। प्राथमिकता: {priority}। {extra}{boundary}',
        'action_type': 'स्वीकृत कार्रवाई: {action_type}। ',
        'outcome': 'परिणाम: {outcome}। ',
        'disposition': 'निस्तारण: {disposition}। ',
        'media': 'फोटो: {media}। ',
        'priority_score': '{band}, स्कोर {score}',
        'priority_interval': '{band}, सीमा {smin} से {smax}',
        'priority_needs_review': 'समीक्षा आवश्यक',
    },
}

_STATIC_SCRIPTS = {
    'en': {
        'capture_intro': 'To record an observation, choose a category, optionally capture up to three photos when safe, and add GPS or a clear landmark.',
        'safe_capture': 'Report only when safe. Do not enter mine property, stand on haul roads, or photograph drivers closely.',
        'offline_save': 'Saving offline commits your report and photos on this device first. It is not received by the server until you reconnect and sync.',
        'help_overview': 'If internet is unavailable, prepare for field while online, save reports locally, and sync when connection returns. Photos guide inspection and do not establish AQI or legal violations.',
        'privacy_notice': 'Your reports and photos are private to your account and authorized site reviewers. Case exports exclude reporter identity by default.',
    },
    'ory': {
        'capture_intro': 'ଏକ ପର୍ଯ୍ୟବେକ୍ଷଣ ରେକର୍ଡ କରିବାକୁ, ବର୍ଗ ବାଛନ୍ତୁ, ସୁରକ୍ଷିତ ଥିଲେ ତିନୋଟି ପର୍ଯ୍ୟନ୍ତ ଫଟୋ ନିଅନ୍ତୁ, ଏବଂ ଜିପିଏସ୍ କିମ୍ବା ସ୍ପଷ୍ଟ ସ୍ଥାନ ଯୋଗ କରନ୍ତୁ।',
        'safe_capture': 'କେବଳ ସୁରକ୍ଷିତ ଥିବାବେଳେ ରିପୋର୍ଟ କରନ୍ତୁ। ଖଣି ଅଞ୍ଚଳ କିମ୍ବା ହଲ୍ ରାସ୍ତା ଭିତରକୁ ଯାଆନ୍ତୁ ନାହିଁ ଏବଂ ଡ୍ରାଇଭରଙ୍କ ନିକଟ ଫଟୋ ଉଠାନ୍ତୁ ନାହିଁ।',
        'offline_save': 'ଅଫଲାଇନ୍ ସେଭ୍ କରିବା ଦ୍ୱାରା ଆପଣଙ୍କ ରିପୋର୍ଟ ପ୍ରଥମେ ଏହି ଡିଭାଇସ୍ ରେ ସୁରକ୍ଷିତ ରହେ। ଇଣ୍ଟରନେଟ୍ ଆସିବା ପରେ ସିଙ୍କ୍ କଲେ ଏହା ସର୍ଭରକୁ ଯିବ।',
        'help_overview': 'ଇଣ୍ଟରନେଟ୍ ନଥିଲେ ଅନଲାଇନ୍ ଥିବାବେଳେ ଫିଲ୍ଡ ପାଇଁ ପ୍ରସ୍ତୁତ ହୁଅନ୍ତୁ, ରିପୋର୍ଟ ସେଭ୍ କରନ୍ତୁ ଏବଂ ସଂଯୋଗ ଫେରିଲେ ସିଙ୍କ୍ କରନ୍ତୁ।',
        'privacy_notice': 'ଆପଣଙ୍କ ରିପୋର୍ଟ ଏବଂ ଫଟୋ କେବଳ ଆପଣଙ୍କ ଆକାଉଣ୍ଟ ଏବଂ ଅନୁମୋଦିତ ସମୀକ୍ଷକଙ୍କ ପାଇଁ ସୀମିତ। ଏକ୍ସପୋର୍ଟରେ ରିପୋର୍ଟରଙ୍କ ପରିଚୟ ବାଦ ଦିଆଯାଏ।',
    },
    'hi': {
        'capture_intro': 'अवलोकन दर्ज करने के लिए श्रेणी चुनें, सुरक्षित होने पर तीन तक फोटो लें, और जीपीएस या स्पष्ट स्थान जोड़ें।',
        'safe_capture': 'केवल सुरक्षित होने पर रिपोर्ट करें। खदान परिसर या हॉल रोड पर न जाएं और चालकों की नजदीकी तस्वीर न लें।',
        'offline_save': 'ऑफलाइन सहेजने पर रिपोर्ट पहले इस डिवाइस पर सुरक्षित होती है। नेटवर्क आने पर सिंक करने के बाद ही यह सर्वर पर पहुंचती है।',
        'help_overview': 'इंटरनेट न होने पर ऑनलाइन रहते हुए फील्ड तैयारी करें, रिपोर्ट स्थानीय रूप से सहेजें, और कनेक्शन लौटने पर सिंक करें।',
        'privacy_notice': 'आपकी रिपोर्ट और फोटो केवल आपके खाते और अधिकृत समीक्षकों के लिए सीमित हैं। केस एक्सपोर्ट में रिपोर्टर की पहचान शामिल नहीं होती।',
    },
}


class TTSUnavailableError(RuntimeError):
    """Raised when voice synthesis is disabled, missing dependencies, or model weights cannot load."""


def is_voice_enabled() -> bool:
    return os.environ.get('SHIELD_FLAG_VOICE_READOUT', '1') == '1'


def model_id() -> str:
    return os.environ.get('OMNIVOICE_MODEL_ID', DEFAULT_MODEL_ID)


def cache_dir() -> Path:
    path = Path(os.environ.get('TTS_CACHE_ROOT', ROOT / '.runtime/tts_cache'))
    path.mkdir(parents=True, exist_ok=True)
    return path


def prompt_dir() -> Path:
    return Path(os.environ.get('TTS_PROMPT_DIR', ROOT / '.runtime/tts_prompts'))


def max_cache_bytes() -> int:
    return int(os.environ.get('TTS_CACHE_MAX_BYTES', str(256 * 1024 * 1024)))


def idle_unload_seconds() -> float:
    return float(os.environ.get('TTS_IDLE_UNLOAD_SECONDS', '300'))


def num_steps() -> int:
    return int(os.environ.get('TTS_NUM_STEP', '16'))


def _can_import(module_name: str) -> bool:
    import sys
    if module_name in sys.modules:
        return True
    try:
        return importlib.util.find_spec(module_name) is not None
    except (ValueError, ModuleNotFoundError):
        return False


def _import_runtime():
    try:
        import torch
        import soundfile as sf
        from omnivoice import OmniVoice
    except ImportError as exc:
        raise TTSUnavailableError(f'OmniVoice runtime dependencies are unavailable: {exc}') from exc
    return torch, sf, OmniVoice


def normalize_spoken_text(text: str, lang: str = 'en') -> str:
    cleaned = re.sub(r'[\x00-\x1f\x7f]+', ' ', text or '')
    cleaned = re.sub(
        r'(\d{4}-\d{2}-\d{2})T(\d{2}:\d{2})(?::\d{2}(?:\.\d+)?)?(?:Z|\+00:00)',
        r'\1 \2 UTC',
        cleaned,
    )
    cleaned = cleaned.replace('_', ' ')
    if lang == 'en':
        cleaned = re.sub(r'\bAQI\b', 'A Q I', cleaned)
        cleaned = re.sub(r'(\d+(?:\.\d+)?)\s*km\b', r'\1 kilometers', cleaned)
        cleaned = re.sub(r'(\d+(?:\.\d+)?)\s*m\b', r'\1 meters', cleaned)
    cleaned = re.sub(r'\s+', ' ', cleaned).strip()
    if len(cleaned) > MAX_SPEECH_CHARS:
        cleaned = cleaned[:MAX_SPEECH_CHARS].rsplit(' ', 1)[0].strip()
    return cleaned


def _format_dt(val) -> str:
    if val is None:
        return 'unknown'
    if hasattr(val, 'isoformat'):
        return val.isoformat()
    return str(val)


def build_task_speech(task_row: dict, report_row: dict, lang: str = 'en') -> str:
    t = _LANG_LABELS.get(lang, _LANG_LABELS['en'])
    extra = t['action_type'].format(action_type=task_row['action_type']) if task_row.get('action_type') else ''
    core = t['task'].format(
        kind=task_row.get('kind', 'inspection'),
        status=task_row.get('status', 'assigned'),
        landmark=report_row.get('landmark_text') or 'coordinates recorded',
        category=report_row.get('category', 'dust_event'),
        due=_format_dt(task_row.get('due_at')),
        instructions=task_row.get('instructions') or 'follow standard protocol',
    )
    return normalize_spoken_text(f'{extra}{core}', lang)


def build_report_speech(view: dict, lang: str = 'en') -> str:
    t = _LANG_LABELS.get(lang, _LANG_LABELS['en'])
    extra_parts = []
    if view.get('closure_outcome'):
        extra_parts.append(t['outcome'].format(outcome=view['closure_outcome']))
    if view.get('disposition'):
        extra_parts.append(t['disposition'].format(disposition=view['disposition']))
    media = view.get('media') or []
    if media:
        states = ', '.join(m.get('state', 'unknown') for m in media)
        extra_parts.append(t['media'].format(media=states))
    core = t['report'].format(
        category=view.get('category', 'dust_event'),
        landmark=view.get('landmark_text') or 'coordinates recorded',
        observed=_format_dt(view.get('observed_at')),
        status=view.get('case_status', 'received'),
        extra=''.join(extra_parts),
        boundary=BOUNDARY_NOTICE if lang == 'en' else '',
    )
    return normalize_spoken_text(core, lang)


def build_case_speech(detail: dict, lang: str = 'en') -> str:
    t = _LANG_LABELS.get(lang, _LANG_LABELS['en'])
    report = detail.get('report') or {}
    prio = detail.get('priority') or {}
    if prio.get('needs_review'):
        prio_str = t['priority_needs_review']
    elif prio.get('score') is not None:
        prio_str = t['priority_score'].format(band=prio.get('band', 'routine'), score=prio['score'])
    else:
        prio_str = t['priority_interval'].format(
            band=prio.get('band', 'routine'),
            smin=prio.get('score_min', 0),
            smax=prio.get('score_max', 100),
        )
    extra_parts = []
    if detail.get('closure_outcome'):
        extra_parts.append(t['outcome'].format(outcome=detail['closure_outcome']))
    if detail.get('disposition'):
        extra_parts.append(t['disposition'].format(disposition=detail['disposition']))
    core = t['case'].format(
        site=detail.get('site_name') or 'Demo site',
        status=detail.get('status', 'received'),
        category=report.get('category', 'dust_event'),
        landmark=report.get('landmark_text') or 'coordinates recorded',
        priority=prio_str,
        extra=''.join(extra_parts),
        boundary=BOUNDARY_NOTICE if lang == 'en' else '',
    )
    return normalize_spoken_text(core, lang)


def static_scripts(lang: str = 'en') -> dict[str, str]:
    return dict(_STATIC_SCRIPTS.get(lang, _STATIC_SCRIPTS['en']))


def _cancel_timer_locked():
    global _unload_timer
    if _unload_timer is not None:
        _unload_timer.cancel()
        _unload_timer = None


def unload_model():
    global _model, _device
    with _lock:
        _cancel_timer_locked()
        was_cuda = _device == 'cuda'
        _model = None
        _device = None
        if was_cuda and _can_import('torch'):
            try:
                import torch
                if torch.cuda.is_available():
                    torch.cuda.empty_cache()
            except Exception:
                pass


def _schedule_unload_locked():
    global _unload_timer
    _cancel_timer_locked()
    delay = idle_unload_seconds()
    if delay > 0:
        _unload_timer = threading.Timer(delay, unload_model)
        _unload_timer.daemon = True
        _unload_timer.start()


def get_voice_status() -> dict:
    enabled = is_voice_enabled()
    mid = model_id()
    with _lock:
        loaded = _model is not None
        active_device = _device
    if not enabled:
        return {
            'enabled': False,
            'engine': 'unavailable',
            'model_id': mid,
            'device': active_device,
            'loaded': loaded,
            'languages': list(VOICE_LANGUAGES),
            'reason': 'Voice readout is disabled by configuration.',
        }
    missing = [pkg for pkg in ('torch', 'soundfile', 'omnivoice') if not _can_import(pkg)]
    if missing:
        return {
            'enabled': True,
            'engine': 'unavailable',
            'model_id': mid,
            'device': None,
            'loaded': False,
            'languages': list(VOICE_LANGUAGES),
            'reason': f"Optional TTS packages not installed: {', '.join(missing)}.",
        }
    if not active_device:
        try:
            import torch
            active_device = 'cuda' if torch.cuda.is_available() else 'cpu'
        except Exception:
            active_device = 'cpu'
    return {
        'enabled': True,
        'engine': 'omnivoice',
        'model_id': mid,
        'device': active_device,
        'loaded': loaded,
        'languages': list(VOICE_LANGUAGES),
    }


def _cache_key(text: str, lang: str, voice_tag: str) -> str:
    payload = f'{model_id()}|{lang}|{voice_tag}|{text}'.encode('utf-8')
    return hashlib.sha256(payload).hexdigest()


def _find_cached(key: str) -> tuple[Path, str] | None:
    root = cache_dir()
    for ext, mime in (('.ogg', 'audio/ogg'), ('.wav', 'audio/wav')):
        candidate = root / f'{key}{ext}'
        if candidate.is_file():
            os.utime(candidate, None)
            return candidate, mime
    return None


def _evict_cache_if_needed():
    root = cache_dir()
    limit = max_cache_bytes()
    files = [p for p in root.iterdir() if p.is_file() and p.suffix in ('.ogg', '.wav')]
    total = sum(p.stat().st_size for p in files)
    if total <= limit:
        return
    # Evict least-recently-used (oldest mtime) files first.
    files.sort(key=lambda p: p.stat().st_mtime)
    for p in files:
        if total <= limit:
            break
        size = p.stat().st_size
        p.unlink(missing_ok=True)
        total -= size


def _encode_audio(sf, samples, sample_rate: int) -> tuple[bytes, str, str]:
    buf = BytesIO()
    try:
        sf.write(buf, samples, sample_rate, format='OGG', subtype='VORBIS')
        return buf.getvalue(), '.ogg', 'audio/ogg'
    except Exception:
        buf = BytesIO()
        sf.write(buf, samples, sample_rate, format='WAV', subtype='PCM_16')
        return buf.getvalue(), '.wav', 'audio/wav'


def _load_prompt(torch, lang: str):
    p = prompt_dir() / f'{lang}.pt'
    if not p.is_file():
        return None
    try:
        return torch.load(p, map_location='cpu', weights_only=True)
    except Exception:
        return torch.load(p, map_location='cpu')


def _ensure_model_locked(torch, OmniVoice):
    global _model, _device
    if _model is not None:
        return _model
    use_cuda = bool(torch.cuda.is_available())
    dev = 'cuda' if use_cuda else 'cpu'
    dtype = torch.float16 if use_cuda else torch.float32
    try:
        _model = OmniVoice.from_pretrained(model_id(), device_map=dev, dtype=dtype, load_asr=False)
        _device = dev
    except Exception as exc:
        _model = None
        _device = None
        raise TTSUnavailableError(f'Failed to load OmniVoice model: {exc}') from exc
    return _model


def _extract_samples(audio_out):
    if isinstance(audio_out, (list, tuple)):
        audio_out = audio_out[0]
    if hasattr(audio_out, 'squeeze'):
        audio_out = audio_out.squeeze()
    if hasattr(audio_out, 'detach'):
        audio_out = audio_out.detach().cpu().numpy()
    return audio_out


def synthesize(text: str, lang: str = 'en') -> tuple[bytes, str, bool]:
    """Synthesize speech for normalized text; returns (audio_bytes, media_type, cache_hit)."""
    if not is_voice_enabled():
        raise TTSUnavailableError('Voice readout is disabled by configuration.')
    if lang not in VOICE_LANGUAGES:
        raise ValueError(f'Unsupported voice language: {lang}')
    normalized = normalize_spoken_text(text, lang)
    if not normalized:
        raise ValueError('No spoken text available for synthesis.')

    prompt_path = prompt_dir() / f'{lang}.pt'
    voice_tag = f'prompt:{int(prompt_path.stat().st_mtime)}' if prompt_path.is_file() else 'auto'
    key = _cache_key(normalized, lang, voice_tag)

    cached = _find_cached(key)
    if cached is not None:
        path, mime = cached
        return path.read_bytes(), mime, True

    torch, sf, OmniVoice = _import_runtime()

    with _lock:
        # Re-check cache after acquiring lock in case another request just populated it.
        cached = _find_cached(key)
        if cached is not None:
            path, mime = cached
            return path.read_bytes(), mime, True

        model = _ensure_model_locked(torch, OmniVoice)
        try:
            prompt = _load_prompt(torch, lang)
            kwargs = {
                'text': normalized,
                'language': lang,
                'num_step': num_steps(),
                'normalize_text': False,
            }
            if prompt is not None:
                kwargs['voice_clone_prompt'] = prompt
            elif lang == 'en':
                kwargs['instruct'] = 'female, moderate pitch, clear steady voice'
            audio_tensor = model.generate(**kwargs)
            samples = _extract_samples(audio_tensor)
            sample_rate = getattr(model, 'sampling_rate', 24000)
        except TTSUnavailableError:
            raise
        except Exception as exc:
            raise TTSUnavailableError(f'OmniVoice synthesis failed: {exc}') from exc
        finally:
            _schedule_unload_locked()

    raw_bytes, ext, mime = _encode_audio(sf, samples, sample_rate)
    dest = cache_dir() / f'{key}{ext}'
    tmp = cache_dir() / f'{key}.{os.getpid()}.{threading.get_ident()}.tmp'
    tmp.write_bytes(raw_bytes)
    tmp.replace(dest)
    _evict_cache_if_needed()
    return raw_bytes, mime, False

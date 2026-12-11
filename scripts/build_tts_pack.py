"""Offline generator for the static multilingual field-guidance audio pack (en, ory, hi).

Synthesizes Tier-1 static guidance scripts into frontend/public/audio/{lang}/{key}.{ext}
plus frontend/public/audio/manifest.json when OmniVoice is installed.
"""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.app.tts import (  # noqa: E402
    TTSUnavailableError,
    VOICE_LANGUAGES,
    get_voice_status,
    static_scripts,
    synthesize,
    unload_model,
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description='Generate static SHIELD guidance audio pack via OmniVoice.')
    parser.add_argument('--out', type=Path, default=ROOT / 'frontend' / 'public' / 'audio', help='Output directory')
    parser.add_argument('--dry-run', action='store_true', help='Print planned assets without running TTS')
    args = parser.parse_args(argv)

    status = get_voice_status()
    if args.dry_run:
        plan = {lang: list(static_scripts(lang).keys()) for lang in VOICE_LANGUAGES}
        print(json.dumps({'status': status, 'plan': plan}, indent=2))
        return 0

    if status['engine'] != 'omnivoice':
        print(f"OmniVoice unavailable ({status.get('reason', 'missing runtime')}); skipping static audio pack generation.")
        return 1

    args.out.mkdir(parents=True, exist_ok=True)
    manifest: dict[str, dict[str, str]] = {}
    try:
        for lang in VOICE_LANGUAGES:
            lang_dir = args.out / lang
            lang_dir.mkdir(parents=True, exist_ok=True)
            manifest[lang] = {}
            for key, text in static_scripts(lang).items():
                try:
                    raw, mime, _ = synthesize(text, lang=lang)
                except TTSUnavailableError as exc:
                    print(f'Synthesis aborted ({lang}/{key}): {exc}')
                    return 1
                ext = '.ogg' if mime == 'audio/ogg' else '.wav'
                target = lang_dir / f'{key}{ext}'
                target.write_bytes(raw)
                manifest[lang][key] = f'/audio/{lang}/{key}{ext}'
                print(f'Generated {target.relative_to(ROOT)} ({len(raw)} bytes)')
    finally:
        unload_model()

    manifest_path = args.out / 'manifest.json'
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding='utf-8')
    print(f'Wrote {manifest_path.relative_to(ROOT)}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

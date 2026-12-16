"""Set up Piper voices or the optional MAX voice model in separate Python environments."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import wave
from contextlib import redirect_stderr, redirect_stdout
from uuid import uuid4
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from jarvisai.agent.responder import fast_reply_phrases
from jarvisai.i18n.strings import Translator
from jarvisai.settings.paths import settings_file
from jarvisai.settings.schema import SettingsStore
from jarvisai.voice.activation import WAKE_ACK_TEXT
from jarvisai.voice.max_voice import (BASE_REPO, BASE_REVISION, MAX_VOICES, MODEL_REPO,
                                      MODEL_REVISION, clip_path, installed_max_voices, max_root,
                                      profile_dir, read_max_options)
from jarvisai.voice.neural import (NEURAL_VOICES, PIPER_VERSION, NeuralVoice, model_path,
                                   natural_speech_text, neural_root, piper_python)
from jarvisai.voice.tts import rate_to_sapi

HOST = "https://huggingface.co/rhasspy/piper-voices/resolve"


def install_voice(root: Path, voice: NeuralVoice) -> None:
    model = model_path(root, voice)
    config = model.with_suffix(".onnx.json")
    model.parent.mkdir(parents=True, exist_ok=True)
    if model.is_file() and config.is_file():
        with model.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() == voice.sha256:
                return
    url = f"{HOST}/{voice.revision}/{voice.source_path}/{model.name}"
    print(f"Downloading {voice.name}...", flush=True)
    with tempfile.TemporaryDirectory(dir=model.parent) as temp:
        downloaded_model = Path(temp) / model.name
        downloaded_config = Path(temp) / config.name
        with urllib.request.urlopen(url, timeout=60) as response, downloaded_model.open("wb") as stream:
            shutil.copyfileobj(response, stream)
        with downloaded_model.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != voice.sha256:
                raise ValueError(f"Checksum mismatch for {voice.model_id}")
        with urllib.request.urlopen(url + ".json", timeout=60) as response:
            data = response.read(128 * 1024)
        settings = json.loads(data)
        if settings.get("audio", {}).get("sample_rate") != 22050:
            raise ValueError(f"Unexpected voice configuration for {voice.model_id}")
        downloaded_config.write_bytes(data)
        downloaded_config.replace(config)
        downloaded_model.replace(model)


PYTHON_VERSIONS = ("3.12", "3.13", "3.11")


def compatible_python(command: list[str]) -> str | None:
    code = ("import sys, struct; "
            "bits = struct.calcsize(\"P\") * 8; "
            "print(f'{sys.version_info.major}.{sys.version_info.minor}|{bits}|{sys.executable}')")
    try:
        probe = subprocess.run([*command, "-X", "utf8", "-c", code], capture_output=True, text=True, encoding="utf-8",
                               errors="replace", timeout=10, check=True)
        version, bits, executable = probe.stdout.strip().split("|", 2)
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    return executable if version in PYTHON_VERSIONS and bits == "64" else None


def choose_base_python(explicit: str | None) -> str:
    if explicit:
        if executable := compatible_python([explicit]):
            return executable
        raise ValueError("--python должен указывать на 64-битный Python 3.11, 3.12 или 3.13.")
    if not getattr(sys, "frozen", False) and (executable := compatible_python([sys.executable])):
        return executable
    for version in PYTHON_VERSIONS:
        launcher = ["py", f"-{version}"] if sys.platform == "win32" else [f"python{version}"]
        if executable := compatible_python(launcher):
            return executable
        if sys.platform == "win32" and (local := os.environ.get("LOCALAPPDATA")):
            path = Path(local) / "Programs" / "Python" / ("Python" + version.replace(".", "")) / "python.exe"
            if executable := compatible_python([str(path)]):
                return executable
    raise ValueError(
        "Для голосового движка нужен 64-битный Python 3.12 либо 3.11/3.13.\n"
        "Установи Python 3.12 с сайта Python и повтори установку голосов."
    )


def setup_command(command: list[str]) -> None:
    """Send dependency installation output to the same selectable log as setup progress."""
    stdout = sys.stdout
    if stdout is not None:
        stdout.flush()
    subprocess.run(command, check=True, stdout=stdout, stderr=subprocess.STDOUT,
                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def install_windows_python() -> None:
    winget = shutil.which("winget")
    if not winget:
        raise ValueError("Установщик Windows не нашёл WinGet. Установи Python 3.12 или 3.13 с сайта Python.")
    print("Подготовка Python 3.12 для текущего пользователя…", flush=True)
    setup_command([winget, "install", "--id", "Python.Python.3.12", "--exact", "--source", "winget",
                   "--architecture", "x64", "--scope", "user", "--silent", "--disable-interactivity",
                   "--accept-package-agreements", "--accept-source-agreements"])


def prepare_environment(root: Path, base: str | None, marker: Path, *, install_python: bool = False) -> Path:
    python = piper_python(root)
    if base is None and python.is_file() and compatible_python([str(python)]):
        return python
    try:
        selected = choose_base_python(base)
    except ValueError:
        if not install_python or base is not None or sys.platform != "win32":
            raise
        install_windows_python()
        selected = choose_base_python(None)
    if python.is_file() and compatible_python([str(python)]):
        probe = subprocess.run([str(python), "-X", "utf8", "-c", "import sys; print(sys._base_executable)"],
                               capture_output=True, text=True, encoding="utf-8", check=True, timeout=10)
        if Path(probe.stdout.strip()).resolve() == Path(selected).resolve():
            return python
    marker.unlink(missing_ok=True)
    current = root / "venv"
    if current.exists():
        backup = root / f"venv-previous-{uuid4().hex[:8]}"
        current.rename(backup)
        print(f"Previous voice environment saved in {backup}", flush=True)
    setup_command([selected, "-m", "venv", str(current)])
    return python


def install_piper(options: argparse.Namespace) -> None:
    voices = [voice for voice in NEURAL_VOICES
              if options.language in (voice.lang, "both") and (not options.voice or voice.model_id == options.voice)]
    if not voices:
        raise ValueError("Выбранный нейроголос не подходит для указанного языка.")
    root = neural_root()
    marker = root / f"piper-{PIPER_VERSION}.ready"
    python = prepare_environment(root, options.python, marker,
                                 install_python=getattr(options, "install_python", False))
    if not marker.is_file():
        setup_command([str(python), "-m", "pip", "install", f"piper-tts=={PIPER_VERSION}"])
        setup_command([str(python), "-c", "import onnxruntime, piper"])
        marker.touch()
    for voice in voices:
        install_voice(root, voice)


REFERENCE_TEXT = {
    "ru": "Добрый вечер. Все системы в норме. Я на связи и готов помочь. Чем займёмся сегодня?",
    "en": "Good evening. All systems are ready. I'm here whenever you need me. What shall we do today?",
}


def validate_wave(path: Path, *, reference: bool = False) -> None:
    with wave.open(str(path), "rb") as audio:
        frames, rate = audio.getnframes(), audio.getframerate()
        if audio.getnchannels() != 1 or audio.getsampwidth() != 2 or not frames or not 8000 <= rate <= 96000:
            raise ValueError(f"Invalid mono PCM16 WAV: {path.name}")
        minimum = 3 if reference else 0
        if not minimum <= frames / rate <= 30:
            raise ValueError(f"Invalid duration: {path.name}. Reference length must be 3–30 seconds.")
        if len(audio.readframes(frames)) != frames * 2:
            raise ValueError(f"Truncated WAV: {path.name}")


def render_batch(command: list[str], phrases: list[tuple[str, str, str, Path, float]]) -> None:
    if not phrases:
        return
    requests = [json.dumps({"voice": voice, "lang": lang, "text": text, "rate": rate, "path": str(path)},
                           ensure_ascii=False) for voice, lang, text, path, rate in phrases]
    check = subprocess.run(command, input="\n".join(requests) + "\n", stdout=subprocess.PIPE,
                           text=True, encoding="utf-8", check=True)
    results = [json.loads(line) for line in check.stdout.splitlines()]
    if len(results) != len(requests) or any(not item.get("ok") for item in results):
        raise RuntimeError(f"MAX voice rendering failed: {results}")
    for _, _, _, path, _ in phrases:
        validate_wave(path)


def render_clips(command: list[str], profile: Path, reply_rate: float) -> None:
    with tempfile.TemporaryDirectory(dir=profile) as temp:
        stage = Path(temp)
        requests = []
        for token, (_, lang) in MAX_VOICES.items():
            name = token.removeprefix("qwen:")
            standard = (WAKE_ACK_TEXT[lang], Translator(lang).t("voice.test_phrase"))
            phrases = [(phrase, 1.0) for phrase in standard]
            phrases.extend((phrase, reply_rate) for phrase in fast_reply_phrases(lang))
            for phrase, rate in phrases:
                text = natural_speech_text(phrase, lang)
                clip = clip_path(profile, name, text, rate)
                if not clip.is_file():
                    requests.append((name, lang, text, stage / clip.name, rate))
        if not requests:
            return
        print("Rendering MAX voice previews and quick responses...", flush=True)
        render_batch([*command, "--profile-dir", str(profile)], requests)
        target = profile / "clips"
        target.mkdir(exist_ok=True)
        for _, _, _, clip, _ in requests:
            clip.replace(target / clip.name)


def install_max(options: argparse.Namespace) -> None:
    root = max_root()
    ready = root / "ready.json"
    python = prepare_environment(root, options.python, ready,
                                 install_python=getattr(options, "install_python", False))
    worker = Path(__file__).with_name("qwen_voice_worker.py")
    previous = read_max_options(root)
    mode = options.device or previous.get("device") or ("cuda" if shutil.which("nvidia-smi") else "cpu")
    references = {"butler-ru": options.butler_reference_ru, "butler-en": options.butler_reference_en}
    supplied = {}
    for name, files in references.items():
        if not files:
            continue
        wav, transcript_file = map(Path, files)
        validate_wave(wav, reference=True)
        transcript = transcript_file.read_text(encoding="utf-8-sig").strip()
        if not transcript or len(transcript) > 800:
            raise ValueError("Enter the exact transcript of the reference recording, up to 800 characters.")
        supplied[name] = wav, transcript
    old_profile = profile_dir(root, previous)
    prefix = [str(python), "-X", "utf8", "-u", str(worker)]
    base = [*prefix, str(root / "base-model"), "--device", mode]
    rate = 2 ** (rate_to_sapi(SettingsStore(settings_file()).load().voice.tts_rate) / 10)
    if old_profile and not supplied and mode == previous["device"] and set(installed_max_voices(root)) == set(MAX_VOICES):
        render_clips(base, old_profile, rate)
        return
    if previous.get("device") != mode:
        ready.unlink(missing_ok=True)
        wheel_type = "cu128" if mode == "cuda" else "cpu"
        subprocess.run([str(python), "-m", "pip", "install", f"torch==2.8.0+{wheel_type}",
                        f"torchaudio==2.8.0+{wheel_type}", "--index-url",
                        f"https://download.pytorch.org/whl/{wheel_type}"], check=True)
        subprocess.run([str(python), "-m", "pip", "install", "qwen-tts==0.1.1", "pytz"], check=True)
    design = [*prefix, str(root / "model"), "--device", mode]
    print("Checking Qwen3-TTS Base model files...", flush=True)
    subprocess.run([*base, "--download", BASE_REPO, BASE_REVISION], check=True)

    with tempfile.TemporaryDirectory(dir=root) as temp:
        stage = Path(temp) / "profile"
        stage.mkdir()
        pending = []
        for token, (_, lang) in MAX_VOICES.items():
            name = token.removeprefix("qwen:")
            wav = stage / f"{name}.wav"
            transcript_path = stage / f"{name}.txt"
            if name in supplied:
                file, transcript = supplied[name]
                shutil.copyfile(file, wav)
            elif old_profile and (old_profile / wav.name).is_file() and (old_profile / transcript_path.name).is_file():
                shutil.copyfile(old_profile / wav.name, wav)
                transcript = (old_profile / transcript_path.name).read_text(encoding="utf-8")
            else:
                transcript = REFERENCE_TEXT[lang]
                pending.append((name, lang, transcript, wav, 1.0))
            transcript_path.write_text(transcript, encoding="utf-8")
        if pending:
            print("Rendering stable MAX voice references...", flush=True)
            subprocess.run([*design, "--download", MODEL_REPO, MODEL_REVISION], check=True)
            render_batch(design, pending)
        render_clips(base, stage, rate)
        generation = uuid4().hex[:12]
        target = root / "profiles" / generation
        target.parent.mkdir(exist_ok=True)
        stage.replace(target)
        marker = Path(temp) / ready.name
        marker.write_text(json.dumps({"device": mode, "profile": generation}), encoding="utf-8")
        marker.replace(ready)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--language", choices=("ru", "en", "both"), default="both")
    parser.add_argument("--voice", choices=[voice.model_id for voice in NEURAL_VOICES],
                        help="Install one Piper voice by model ID")
    parser.add_argument("--python", help="Path to a compatible 64-bit Python executable")
    parser.add_argument("--install-python", action="store_true", help="Install 64-bit Python with WinGet when required")
    parser.add_argument("--log-file", type=Path, help="Capture status and errors without a console")
    parser.add_argument("--max", action="store_true", help="Install the separate Qwen3-TTS MAX voices")
    parser.add_argument("--device", choices=("cuda", "cpu"), help="MAX synthesis device")
    for lang in ("ru", "en"):
        parser.add_argument(f"--butler-reference-{lang}", nargs=2, metavar=("WAV", "TRANSCRIPT_TXT"),
                            help=f"Use an authorized local {lang.upper()} speaker recording for Butler")
    options = parser.parse_args()
    if (options.butler_reference_ru or options.butler_reference_en) and not options.max:
        parser.error("Butler references are available with --max")
    if options.voice and options.max:
        parser.error("--voice selects a Piper model and cannot be used with --max")
    if options.device and not options.max:
        parser.error("--device is available with --max")
    if options.log_file is not None:
        with options.log_file.open("w", encoding="utf-8", buffering=1) as stream:
            with redirect_stdout(stream), redirect_stderr(stream):
                return install_selected(options)
    return install_selected(options)


def install_selected(options: argparse.Namespace) -> int:
    try:
        if options.max:
            install_max(options)
        else:
            install_piper(options)
    except (subprocess.SubprocessError, RuntimeError, ValueError, OSError, EOFError, wave.Error) as exc:
        print(f"Не удалось установить голоса. {exc}", file=sys.stderr)
        return 1
    print("Голоса установлены.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

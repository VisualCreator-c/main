"""Самопроверка голосовой системы НА ВАШЕМ ПК (Windows 10/11): что реально видит система.

    python scripts/voice_selftest.py                 # устройства, модели, голоса SAPI5, горячая клавиша
    python scripts/voice_selftest.py --mic 5         # + 5 секунд записи: уровень и распознанный текст
    python scripts/voice_selftest.py --speak         # + фраза каждым найденным голосом SAPI5
    python scripts/voice_selftest.py --wake 20       # + 20 с ожидания «Jarvis»/«Джарвис» (печатает события)
    python scripts/voice_selftest.py --mic-all       # по 2 с записи с КАЖДОГО микрофона: какой реально слышит голос
    python scripts/voice_selftest.py --mic 6 --lang ru   # запись + распознавание только русским (или --lang en)
    python scripts/voice_selftest.py --wav cmd.wav   # распознать готовый WAV (любая частота, 16 бит) без микрофона
    python scripts/voice_selftest.py --nlu "Открой браузер" --nlu "Open the browser"   # текст → намерение (без аудио)
    python scripts/voice_selftest.py --hotkey 15     # ждать нажатие горячей клавиши 15 с (по умолчанию не ждёт)

Ничего не меняет в настройках. Результат присылайте целиком: он показывает, какие части не заработали.
"""
from __future__ import annotations

import argparse
import queue
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))


def section(title: str) -> None:
    print(f"\n=== {title} ===")


def check_devices() -> None:
    section("Микрофоны и устройства вывода (sounddevice)")
    from jarvisai.voice.audio_in import MicError, list_devices
    for kind in ("input", "output"):
        try:
            devs = list_devices(kind)
        except MicError as exc:
            print(f"{kind}: ОШИБКА {exc}")
            continue
        print(f"{kind}: {len(devs)}")
        for d in devs:
            print(f"  [{d.index}] {d.name}{'  (по умолчанию)' if d.default else ''}")


def check_models():
    section("Модели Vosk")
    from jarvisai.voice.stt import VoskBackend, default_model_roots, load_vocabulary
    for r in default_model_roots():
        print("ищу в:", r)
    b = VoskBackend()
    langs = b.available_languages()
    if langs:
        print("найдены языки:", ", ".join(f"{l} → {b.model_dir(l).name}" for l in langs))
    else:
        print("найдены языки: НЕТ — РАСПОЗНАВАНИЕ РЕЧИ НЕВОЗМОЖНО, пока не установлены модели:")
        print("   .\\.venv\\Scripts\\python.exe scripts\\fetch_vosk_models.py")
    try:
        import vosk  # noqa: F401
        print("модуль vosk: импортируется")
    except ImportError as exc:
        print("модуль vosk: НЕ УСТАНОВЛЕН:", exc)
    from jarvisai.voice import wake
    for lang in langs:
        vocab = b.vocabulary(lang)
        dynamic_grammar = b.supports_dynamic_grammar(lang)
        mode, variants = wake.choose_mode(lang, vocab, dynamic_grammar=dynamic_grammar)
        vocab_label = ("не найден (допустимо для small-модели)" if vocab is None
                       else f"{len(vocab)} слов")
        print(f"[{lang}] словарь: {vocab_label}; динамическая грамматика: "
              f"{'доступна' if dynamic_grammar else 'не обнаружена'}; "
              f"wake-word режим: {mode}; варианты: {variants}")
    return b


def check_sapi() -> list:
    section("Голоса Windows SAPI5")
    if sys.platform != "win32":
        print("не Windows — пропущено")
        return []
    try:
        from jarvisai.voice.tts import Sapi5Engine
        eng = Sapi5Engine()
    except Exception as exc:                          # noqa: BLE001
        print("SAPI5 недоступен:", type(exc).__name__, exc, "(нужен pywin32)")
        return []
    voices = eng.voices()
    print(f"голосов: {len(voices)}")
    for v in voices:
        print(f"  {v.name}  язык={v.lang}  lcid={hex(v.lcid)}\n    id={v.id}")
    print("устройства вывода SAPI:", eng.outputs())
    for lang in ("ru", "en"):
        if not any(v.lang == lang for v in voices):
            print(f"! нет голоса для языка '{lang}'")
    eng.close()
    return voices


def speak_all(voices) -> None:
    section("Озвучивание каждым голосом")
    from jarvisai.voice.tts import Sapi5Engine
    eng = Sapi5Engine()
    for v in voices:
        text = "Привет, я Джарвис. Готово." if v.lang == "ru" else "Hello, this is Jarvis. Done."
        print(f"говорю: {v.name}")
        eng.configure(v.id, 0, 80, None)
        print("  ->", eng.speak(text))
    eng.close()


def check_hotkey(wait: float) -> None:
    section("Горячая клавиша Ctrl+Alt+J")
    if sys.platform != "win32":
        print("не Windows — пропущено")
        return
    from jarvisai.voice.hotkey import HotkeyManager, Win32HotkeyBackend
    pressed = queue.Queue()
    mgr = HotkeyManager(Win32HotkeyBackend(), lambda: pressed.put(1), debounce=0.0)
    st = mgr.apply("Ctrl+Alt+J")
    print("регистрация:", st)
    if st.ok and wait > 0:
        print(f">>> НАЖМИТЕ Ctrl+Alt+J СЕЙЧАС (ждём {wait:g} с; можно из другого окна)…", flush=True)
        try:
            pressed.get(timeout=wait)
            print("нажатие получено: OK")
        except queue.Empty:
            print("нажатие НЕ получено: либо не нажали, либо сочетание перехватывает другая программа/раскладка")
    elif st.ok:
        print("регистрация прошла; нажатие не проверялось (запустите с --hotkey 15)")
    mgr.shutdown()


def _stats(db: list[float], raw_peak: int, clipped: int, total: int, zeros: int, dc: float) -> list[str]:
    import numpy as np
    out = []
    if not db:
        return ["нет ни одного блока звука"]
    a = np.array(db)
    out.append(f"уровень, дБ от полной шкалы: p10={np.percentile(a, 10):.0f} p50={np.percentile(a, 50):.0f}"
               f" p90={np.percentile(a, 90):.0f} макс={a.max():.0f}; пик отсчёта {raw_peak}/32767")
    out.append(f"блоков {total}, из них цифровой ноль {zeros}, клиппинг отсчётов {100.0 * clipped / max(1, total * 320):.2f}%,"
               f" смещение нуля {dc:+.0f}")
    if zeros > 0.9 * total:
        out.append("ВЫВОД: почти сплошной цифровой ноль — приложение получает ТИШИНУ (микрофон отключён в Windows,"
                   " запрещён в «Конфиденциальность → Микрофон», выбрано не то устройство или эксклюзивный режим другой программы)")
    elif np.percentile(a, 90) < -55:
        out.append("ВЫВОД: сигнал очень тихий (p90 < −55 дБ): поднимите уровень микрофона в Windows"
                   " (Параметры → Звук → Ввод) или выберите другое устройство (--mic-all)")
    elif clipped > 0.01 * total * 320:
        out.append("ВЫВОД: сильный клиппинг: уменьшите уровень микрофона в Windows, иначе слова искажаются")
    elif a.max() - np.percentile(a, 10) < 12:
        out.append("ВЫВОД: почти нет разницы между речью и фоном — вы говорили? Или шум громче голоса")
    else:
        out.append("ВЫВОД: звук приходит, динамический диапазон нормальный")
    return out


def _record(mic, seconds: float, pipe=None, show_level: bool = True):
    """Читает блоки `seconds` секунд; возвращает (статистика-строки, события конвейера)."""
    import numpy as np
    from jarvisai.voice.vad import Vad, frame_db
    vad = Vad(0.5)
    db, total, clipped, zeros, raw_peak, dc_sum, vad_events = [], 0, 0, 0, 0, 0.0, []
    evs = []
    t_end = time.monotonic() + seconds
    while True:
        remaining = t_end - time.monotonic()
        if remaining <= 0:
            break
        f = mic.read(min(0.1, remaining))
        if f is None:
            continue
        # A read may return just after its timeout. Do not feed post-deadline
        # frames to the pipeline: its own max_seconds uses the same audio window.
        if time.monotonic() > t_end:
            break
        total += 1
        raw_peak = max(raw_peak, int(np.abs(f.astype(np.int32)).max()))
        clipped += int((np.abs(f.astype(np.int32)) >= 32760).sum())
        zeros += int(not f.any())
        dc_sum += float(f.mean())
        d = frame_db(f)
        db.append(d)
        for e in vad.process(f)[0]:
            vad_events.append(f"{e.kind}@{e.t:.1f}с")
        if show_level:
            print(f"\rуровень {d:6.1f} дБ {'#' * max(0, int((d + 60) / 60 * 40)):<40}", end="", flush=True)
        if pipe is not None:
            for e in pipe.feed(f):
                if e.kind in ("partial", "final", "timeout", "wake"):
                    print(f"\n  {e.kind}: {e.data}")
                    evs.append(e)
    lines = _stats(db, raw_peak, clipped, total, zeros, dc_sum / max(1, total))
    lines.append(f"VAD (чувствительность 0.5): порог {vad.threshold_db:.0f} дБ, шум-пол {vad.floor_db:.0f} дБ,"
                 f" события: {' '.join(vad_events) or 'речь не обнаружена'}")
    lines.append(f"поток: {mic.rate} Гц, блоков принято {mic.blocks_in}, флагов PortAudio {mic.status_events},"
                 f" потеряно блоков {mic.dropped_blocks}")
    return lines, evs


def _make_pipeline(lang: str, *, wake_debug: bool = False, start_timeout: float = 6.0):
    from jarvisai.voice.pipeline import PipelineConfig, VoicePipeline
    from jarvisai.voice.stt import VoskBackend
    return VoicePipeline(VoskBackend(), PipelineConfig(wake_enabled=False, stt_language=lang,
                                                        wake_debug=wake_debug, start_timeout=start_timeout))


def _mic_prompt(lang: str) -> str:
    if lang == "ru":
        return 'говорите: «Открой браузер»'
    if lang == "en":
        return 'say: "Open the browser"'
    return 'say a short command in Russian or English'


def test_mic(seconds: float, lang: str = "auto", device: str | None = None) -> None:
    capture_seconds = seconds + 2.0
    section(f"Запись микрофона {seconds:g} с + 2 с на начало/завершение фразы "
            f"(всего {capture_seconds:g} с; язык: {lang}) — {_mic_prompt(lang)}")
    from jarvisai.voice.audio_in import MicCapture, MicError
    from jarvisai.voice.pipeline import SttUnavailable
    mic = MicCapture(device)
    try:
        mic.open()
    except MicError as exc:
        print("не открылся:", exc.code, exc.detail)
        return
    print("устройство:", mic.device.name if mic.device else "?")
    # STT, VAD statistics and capture must share one deadline. The extra two
    # seconds let the user begin speaking after reading the prompt and leave
    # room for the end-of-utterance silence.
    pipe = _make_pipeline(lang, start_timeout=capture_seconds)
    try:
        pipe.start_manual("test", capture_seconds)
    except SttUnavailable as exc:
        print(f"Vosk: {exc} — проверяется только уровень")
        pipe = None
    lines, evs = _record(mic, capture_seconds, pipe)
    mic.close()
    print()
    print("\n".join(lines))
    finals = [e for e in evs if e.kind == "final"]
    if pipe is not None and not finals:
        reasons = [e.data.get("reason") for e in evs if e.kind == "timeout"]
        print("распознавание: итогового текста нет", f"(причина: {reasons[0]})" if reasons else "")
    for e in finals:
        _print_nlu(e.data["text"])


def test_mic_all() -> None:
    section("Все микрофоны: по 2 с — говорите всё время (считайте вслух)")
    from jarvisai.voice.audio_in import MicCapture, MicError, list_devices
    for d in list_devices("input"):
        mic = MicCapture(d.name)
        print(f"\n[{d.index}] {d.name}")
        try:
            mic.open()
        except MicError as exc:
            print("  не открылся:", exc.code, exc.detail)
            continue
        lines, _ = _record(mic, 2.0, None, show_level=False)
        mic.close()
        print("  " + "\n  ".join(lines))


def _print_nlu(text: str) -> None:
    from jarvisai.agent.nlu import default_nlu
    try:
        intents = default_nlu().parse(text)
    except Exception as exc:                     # noqa: BLE001
        print(f"  NLU: ОШИБКА {type(exc).__name__}: {exc}")
        return
    print(f"  текст: {text!r}")
    for it in intents:
        print(f"  → намерение {it.name} слоты={dict(it.slots)} уверенность={it.confidence:.2f} язык={it.lang}")
    if not intents or any(i.name == "unknown" for i in intents):
        print("  ! фраза не распознана как команда (это сбой NLU/распознавания, а не отсутствие инструмента Windows)")


def test_wav(path: str, lang: str) -> None:
    section(f"Распознавание WAV: {path} (язык: {lang})")
    import wave
    import numpy as np
    from jarvisai.voice.audio_in import Resampler
    from jarvisai.voice.pipeline import SttUnavailable
    from jarvisai.voice.vad import FRAME
    with wave.open(path, "rb") as w:
        ch, width, rate, n = w.getnchannels(), w.getsampwidth(), w.getframerate(), w.getnframes()
        raw = w.readframes(n)
    if width != 2:
        print("нужен WAV 16 бит (PCM)")
        return
    x = np.frombuffer(raw, np.int16).astype(np.float32).reshape(-1, ch)[:, 0] / 32768.0
    x = Resampler(rate).process(x) if rate != 16000 else x
    pcm = np.clip(x * 32768.0, -32768, 32767).astype(np.int16)
    pcm = np.concatenate([pcm, np.zeros(16000 * 2, np.int16)])           # хвост тишины: завершить фразу
    pipe = _make_pipeline(lang)
    try:
        pipe.start_manual("test", len(pcm) / 16000 + 1)
    except SttUnavailable as exc:
        print("Vosk:", exc, "— установите модели (fetch_vosk_models.py)")
        return
    finals = []
    for i in range(0, len(pcm) - FRAME, FRAME):
        for e in pipe.feed(pcm[i:i + FRAME]):
            if e.kind in ("partial", "final", "timeout"):
                print(f"  {e.kind}: {e.data}")
                if e.kind == "final":
                    finals.append(e)
    for e in finals:
        _print_nlu(e.data["text"])
    if not finals:
        print("итогового текста нет")


def test_wake(seconds: float, lang: str = "auto", device: str | None = None) -> None:
    wake_prompt = {
        "ru": 'скажите «Джарвис, открой браузер»',
        "en": 'say "Jarvis, open the browser"',
        "auto": 'say «Джарвис, открой браузер» or "Jarvis, open the browser"',
    }[lang]
    section(f"Ожидание wake-word {seconds:g} с — {wake_prompt}")
    from jarvisai.voice.audio_in import MicCapture, MicError
    from jarvisai.voice.pipeline import PipelineConfig, SttUnavailable, VoicePipeline
    from jarvisai.voice.stt import VoskBackend
    mic = MicCapture(device)
    try:
        mic.open()
        pipe = VoicePipeline(VoskBackend(), PipelineConfig(stt_language=lang, wake_debug=True))
        pipe.start_wake()
    except MicError as exc:
        print("микрофон не открылся:", exc.code, exc.detail)
        return
    except SttUnavailable as exc:
        print(f"Vosk: {exc}. Установите модели: .\\.venv\\Scripts\\python.exe scripts\\fetch_vosk_models.py")
        mic.close()
        return
    print("режим wake-word:", pipe.wake_mode)
    from jarvisai.voice.vad import frame_db
    t_end = time.monotonic() + seconds
    t_cpu = time.process_time()
    next_meter = time.monotonic()
    while time.monotonic() < t_end:
        f = mic.read(0.1)
        if f is None:
            continue
        events = pipe.feed(f)
        for e in events:
            if e.kind in ("wake_debug", "wake", "partial", "final", "timeout", "state"):
                print(f"{time.strftime('%H:%M:%S')} {e.kind}: {e.data}")
                if e.kind == "final":
                    _print_nlu(e.data["text"])
        # If VAD never forms a segment, show why: live level vs. adaptive threshold.
        now = time.monotonic()
        if now >= next_meter:
            print(f"{time.strftime('%H:%M:%S')} audio-meter: {frame_db(f):.1f} dB, "
                  f"VAD threshold={pipe.vad.threshold_db:.1f} dB, "
                  f"noise-floor={pipe.vad.floor_db:.1f} dB, "
                  f"in_speech={pipe.vad.in_speech}, wake_mode={pipe.wake_mode}")
            next_meter = now + 1.0
    cpu = (time.process_time() - t_cpu) / seconds * 100
    print(f"средняя нагрузка процесса: {cpu:.1f}% одного ядра (включая речь, если она была)")
    mic.close()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--mic", type=float, default=0.0)
    ap.add_argument("--speak", action="store_true")
    ap.add_argument("--wake", type=float, default=0.0)
    ap.add_argument("--mic-all", action="store_true")
    ap.add_argument("--lang", choices=("auto", "ru", "en"), default="auto")
    ap.add_argument("--device", default=None, help="имя микрофона (как в списке выше)")
    ap.add_argument("--wav", default=None)
    ap.add_argument("--nlu", action="append", default=[])
    ap.add_argument("--hotkey", type=float, default=0.0, help="сколько секунд ждать нажатия горячей клавиши")
    a = ap.parse_args()
    print(f"Python {sys.version.split()[0]} · {sys.platform}")
    check_devices()
    check_models()
    voices = check_sapi()
    check_hotkey(a.hotkey)
    if a.speak and voices:
        speak_all(voices)
    if a.nlu:
        section("NLU: текст → намерение")
        for t in a.nlu:
            _print_nlu(t)
    if a.mic_all:
        test_mic_all()
    if a.mic:
        test_mic(a.mic, a.lang, a.device)
    if a.wav:
        test_wav(a.wav, a.lang)
    if a.wake:
        test_wake(a.wake, a.lang, a.device)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

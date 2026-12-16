"""Голос (этап 4): микрофон → VAD → wake-word → STT (Vosk) → Jarvis Core → TTS (SAPI5).

Платформо-независимая логика (vad, wake, stt, pipeline, client, controller) тестируется на любой ОС;
Windows-специфичное (SAPI5, RegisterHotKey, QProcess) изолировано в tts.py, hotkey.py и ui/voice_bridge.py.
"""

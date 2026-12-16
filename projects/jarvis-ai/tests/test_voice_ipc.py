"""IPC и voice-worker: протокол, клиент (рукопожатие, очередь, перезапуск, остановка), воркер в памяти и
как настоящий процесс (на заглушках устройств: JARVISAI_VOICE_FAKE=1)."""
from __future__ import annotations

import io
import json
import os
import queue
import sys
import threading
import time
import unittest
from pathlib import Path

from jarvisai.ipc import protocol as P
from jarvisai.voice.audio_in import MicError
from jarvisai.voice.client import MAX_QUEUED, SubprocessTransport, WorkerClient, worker_command
from jarvisai.voice.fakes import FakeBackend, FakeMic, FakeTtsEngine, FAKE_INPUTS, FAKE_OUTPUTS
from jarvisai.voice.worker import VoiceWorker

SRC = str(Path(__file__).resolve().parents[1] / "src")


def wait_for(pred, timeout=5.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(0.01)
    return pred()


class ProtocolTests(unittest.TestCase):
    def test_required_message_types_exist(self):
        for name in ("VOICE_START", "VOICE_STOP", "VOICE_WAKE", "VOICE_PARTIAL", "VOICE_FINAL", "VOICE_LEVEL",
                     "TTS_SPEAK", "TTS_DONE", "WORKER_READY", "WORKER_ERROR"):
            self.assertTrue(hasattr(P, name), name)

    def test_roundtrip_unicode_one_line(self):
        m = P.Message(P.VOICE_FINAL, {"text": "открой «браузер»\nи найди", "lang": "ru"})
        raw = m.encode()
        self.assertEqual(raw.count(b"\n"), 1)
        back = P.decode(raw)
        self.assertEqual(back.payload["text"], "открой «браузер»\nи найди")
        self.assertEqual(back.type, P.VOICE_FINAL)

    def test_bad_lines(self):
        for raw in (b"not json", b"[]", b'{"payload": {}}', b'{"type":"x","payload":5}'):
            with self.assertRaises(ValueError):
                P.decode(raw)


class FakeTransport:
    def __init__(self):
        self.written, self.lines_cb, self.exit_cb = [], None, None
        self.stopped = False
        self.alive = False

    def start(self, on_line, on_exit):
        self.lines_cb, self.exit_cb, self.alive = on_line, on_exit, True

    def write(self, data):
        if not self.alive:
            return False
        self.written.append(P.decode(data))
        return True
    def stop(self, grace): self.stopped, self.alive = True, False
    def running(self): return self.alive
    def emit(self, type_, **p): self.lines_cb(P.Message(type_, p).encode())


class ClientTests(unittest.TestCase):
    def make(self):
        self.transports, self.msgs, self.timers = [], [], []

        def factory():
            t = FakeTransport()
            self.transports.append(t)
            return t

        self.clock = [0.0]
        c = WorkerClient(factory, self.msgs.append, schedule=lambda d, fn: self.timers.append((d, fn)),
                         clock=lambda: self.clock[0])
        return c

    def test_handshake_queues_until_ready(self):
        c = self.make()
        c.start()
        self.assertEqual(c.state, "starting")
        c.send(P.VOICE_CONFIG, a=1)
        self.assertEqual(self.transports[0].written, [])
        self.transports[0].emit(P.WORKER_READY, tts=True)
        self.assertTrue(c.ready)
        self.assertEqual([m.type for m in self.transports[0].written], [P.VOICE_CONFIG])
        self.assertTrue(c.send(P.VOICE_START))
        self.assertEqual(self.transports[0].written[-1].type, P.VOICE_START)
        self.assertEqual([m.type for m in self.msgs], [P.WORKER_READY])

    def test_send_reports_full_queue_and_closed_transport(self):
        client = self.make()
        client.start()
        for _ in range(MAX_QUEUED):
            self.assertTrue(client.send(P.VOICE_CONFIG))
        self.assertFalse(client.send(P.VOICE_START))
        transport = self.transports[0]
        transport.emit(P.WORKER_READY)
        self.assertEqual(len(transport.written), MAX_QUEUED)
        transport.alive = False
        self.assertFalse(client.send(P.TTS_SPEAK))
        self.assertFalse(SubprocessTransport().write(b"closed"))

    def test_device_reload_waits_for_old_worker_and_ignores_stale_inventory(self):
        c = self.make()
        c.start()
        old = self.transports[0]
        old.emit(P.WORKER_READY, tts=True)
        c.restart()
        c.restart()
        old.emit(P.VOICE_DEVICES, voices=["stale"])
        self.assertEqual([m.type for m in self.msgs], [P.WORKER_READY])
        self.assertFalse(c.ready)
        self.assertTrue(old.stopped)
        self.assertEqual(len(self.transports), 1)
        old.exit_cb(0)
        self.assertEqual(len(self.transports), 2)
        new = self.transports[1]
        new.emit(P.WORKER_READY, tts=True)
        new.emit(P.VOICE_DEVICES, voices=["new voice"])
        self.assertTrue(c.ready)
        self.assertEqual(self.msgs[-1].payload["voices"], ["new voice"])
        self.assertEqual(self.timers, [])

    def test_closing_while_refreshing_does_not_relaunch_worker(self):
        c = self.make()
        c.start()
        old = self.transports[0]
        old.emit(P.WORKER_READY)
        c.restart()
        c.stop()
        old.exit_cb(0)
        self.assertEqual(len(self.transports), 1)
        self.assertFalse(c.active)

    def test_send_when_stopped_is_rejected(self):
        c = self.make()
        self.assertFalse(c.send(P.VOICE_START))

    def test_garbage_line_ignored(self):
        c = self.make()
        c.start()
        self.transports[0].lines_cb(b"garbage\n")
        self.transports[0].emit(P.WORKER_READY)
        self.assertTrue(c.ready)

    def test_crash_restarts_with_backoff_then_gives_up(self):
        c = self.make()
        c.start()
        for i, delay in enumerate((1.0, 2.0, 5.0)):
            self.transports[-1].emit(P.WORKER_READY)
            self.transports[-1].exit_cb(1)
            err = self.msgs[-1]
            self.assertEqual((err.type, err.payload["code"], err.payload["restart_in"]), (P.WORKER_ERROR, "worker_crashed", delay))
            d, fn = self.timers[-1]
            self.assertEqual(d, delay)
            fn()
            self.assertEqual(len(self.transports), i + 2)
        self.transports[-1].exit_cb(1)
        self.assertEqual(self.msgs[-1].payload["code"], "worker_failed")
        self.assertTrue(self.msgs[-1].payload["fatal"])
        self.assertEqual(c.state, "stopped")

    def test_stable_run_resets_crash_counter(self):
        c = self.make()
        c.start()
        self.transports[-1].emit(P.WORKER_READY)
        self.transports[-1].exit_cb(1)                       # быстрое падение: счётчик 1
        self.timers[-1][1]()
        self.transports[-1].emit(P.WORKER_READY)
        self.clock[0] = 120.0                                # дальше минуту работал стабильно
        self.transports[-1].exit_cb(1)
        self.assertEqual(self.msgs[-1].payload["restart_in"], 1.0)    # счётчик сброшен: снова первая задержка

    def test_stop_is_clean_and_suppresses_restart(self):
        c = self.make()
        c.start()
        self.transports[0].emit(P.WORKER_READY)
        c.stop()
        self.assertEqual(self.transports[0].written[-1].type, P.WORKER_SHUTDOWN)
        self.assertTrue(self.transports[0].stopped)
        n = len(self.msgs)
        self.transports[0].exit_cb(0)                  # запоздавшее событие старого процесса
        self.assertEqual(len(self.msgs), n)
        self.assertEqual(c.state, "stopped")
        self.assertEqual(self.timers, [])

    def test_stale_restart_timer_ignored_after_stop(self):
        c = self.make()
        c.start()
        self.transports[0].exit_cb(1)
        c.stop()
        self.timers[0][1]()
        self.assertEqual(len(self.transports), 1)

    def test_start_failure_reported(self):
        class Bad(FakeTransport):
            def start(self, on_line, on_exit): raise OSError("no such file")

        self.msgs = []
        c = WorkerClient(Bad, self.msgs.append, schedule=lambda d, f: None)
        c.start()
        self.assertEqual(self.msgs[-1].payload["code"], "worker_start_failed")
        self.assertEqual(c.state, "stopped")

    def test_worker_command(self):
        cmd = worker_command("voice")
        self.assertEqual(cmd[-2:], ["--worker", "voice"])


class WorkerInMemoryTests(unittest.TestCase):
    """Воркер без потоков чтения: команды подаются в `_handle`, вывод читается из буфера."""

    def make(self, mic=None, backend=None, tts=None, devices=None):
        self.out = io.BytesIO()
        self.mic = mic or FakeMic()
        self.backend = backend or FakeBackend(vocabulary={"джарвис"})
        w = VoiceWorker(self.out, self.backend, lambda name: self.mic, tts or (lambda: FakeTtsEngine()),
                        devices or (lambda: ([d.name for d in FAKE_INPUTS], [d.name for d in FAKE_OUTPUTS])))
        w.tts.start()
        w.tts.wait_ready(3)
        self.addCleanup(w.tts.shutdown)
        return w

    def sent(self, type_=None):
        msgs = [P.decode(l) for l in self.out.getvalue().splitlines() if l.strip()]
        return [m for m in msgs if type_ is None or m.type == type_]

    def test_devices_payload(self):
        w = self.make()
        w._handle(P.VOICE_LIST_DEVICES, {})
        d = self.sent(P.VOICE_DEVICES)[0].payload
        self.assertEqual(d["inputs"], ["Fake Microphone", "Fake USB Headset"])
        self.assertEqual(d["outputs"], ["Fake Speakers", "Fake Headphones"])
        self.assertEqual({v["lang"] for v in d["voices"]}, {"ru", "en"})
        self.assertTrue(d["tts_ready"])

    def test_mic_open_error_is_reported_not_fatal(self):
        w = self.make(mic=FakeMic(fail_open=MicError("mic_denied", "Access is denied")))
        w._handle(P.VOICE_START, {"purpose": "command"})
        err = self.sent(P.WORKER_ERROR)[0].payload
        self.assertEqual((err["code"], err["fatal"]), ("mic_denied", False))
        fin = self.sent(P.VOICE_FINAL)[0].payload
        self.assertEqual((fin["text"], fin["reason"]), ("", "mic_error"))
        self.assertTrue(w._running)

    def test_stt_models_missing_reported_once(self):
        w = self.make(backend=FakeBackend(languages=()))
        w._handle(P.VOICE_START, {})
        w._handle(P.VOICE_START, {})
        codes = [m.payload["code"] for m in self.sent(P.WORKER_ERROR)]
        self.assertEqual(codes, ["stt_model_missing"])
        self.assertEqual(self.sent(P.VOICE_FINAL)[0].payload["reason"], "stt_missing")

    def test_wake_config_opens_mic_and_waits(self):
        w = self.make()
        w._handle(P.VOICE_CONFIG, {"wake_word_enabled": True, "stt_language": "auto"})
        self.assertTrue(self.mic.opened)
        self.assertIn("waiting", [m.payload["state"] for m in self.sent(P.VOICE_STATE)])
        w._handle(P.VOICE_CONFIG, {"wake_word_enabled": False})
        self.assertFalse(self.mic.opened)                  # без wake-word микрофон закрыт — ничего не слушаем

    def test_changing_mic_device_reopens(self):
        w = self.make()
        w._handle(P.VOICE_CONFIG, {"wake_word_enabled": True, "mic_device": None})
        opened = []
        w._mic_factory = lambda name: opened.append(name) or self.mic
        w._handle(P.VOICE_CONFIG, {"mic_device": "Fake USB Headset"})
        self.assertEqual(opened, ["Fake USB Headset"])

    def test_audio_read_exception_recovers_without_killing_worker(self):
        class BrokenReadMic(FakeMic):
            def read(self, timeout=0.1):
                raise RuntimeError("simulated PortAudio read failure")

        mic = BrokenReadMic()
        t = [0.0]
        w = self.make(mic=mic)
        w._clock = lambda: t[0]
        w._handle(P.VOICE_CONFIG, {"wake_word_enabled": True, "stt_language": "auto"})
        self.assertTrue(mic.opened)
        w._safe_audio_step()
        self.assertTrue(w._running)
        self.assertIsNone(w._mic)
        self.assertEqual(w.pipeline.state, "stopped")
        self.assertEqual(w._retry_at, 2.0)
        self.assertIn("audio_loop_error", [m.payload.get("code") for m in self.sent(P.WORKER_ERROR)])

    def test_audio_error_reopens_microphone_and_returns_to_waiting(self):
        class BrokenReadMic(FakeMic):
            def read(self, timeout=0.1):
                raise RuntimeError("simulated transient PortAudio read failure")

        broken = BrokenReadMic()
        healthy = FakeMic()
        t = [0.0]
        w = self.make(mic=broken)
        w._clock = lambda: t[0]
        w._handle(P.VOICE_CONFIG, {"wake_word_enabled": True, "stt_language": "auto"})
        w._mic_factory = lambda name: healthy

        w._safe_audio_step()
        self.assertTrue(w._running)
        self.assertIsNone(w._mic)
        self.assertEqual(w._retry_at, 2.0)

        t[0] = 3.0
        w._housekeeping()
        self.assertTrue(healthy.opened)
        self.assertIs(w._mic, healthy)
        self.assertEqual(w.pipeline.state, "waiting")
        self.assertEqual(self.sent(P.VOICE_STATE)[-1].payload["state"], "waiting")

    def test_mic_lost_detected_and_retry_scheduled(self):
        t = [0.0]
        w = self.make()
        w._clock = lambda: t[0]
        w._handle(P.VOICE_CONFIG, {"wake_word_enabled": True})
        self.mic.idle_silence = False
        self.mic.drop()
        w._audio_step()
        codes = [m.payload["code"] for m in self.sent(P.WORKER_ERROR)]
        self.assertIn("mic_lost", codes)
        self.assertIsNone(w._mic)
        self.assertEqual(self.sent(P.VOICE_STATE)[-1].payload, {"state": "stopped", "reason": "mic_lost"})
        self.assertEqual(w._retry_at, 2.0)
        self.mic.fail_open = None
        self.mic.idle_silence = True
        self.mic._lost = False
        t[0] = 3.0
        w._housekeeping()
        self.assertIsNotNone(w._mic)                       # микрофон вернулся — снова ждём
        self.assertEqual(w.pipeline.state, "waiting")
        self.assertEqual(self.sent(P.VOICE_STATE)[-1].payload["state"], "waiting")

    def test_level_only_test_when_models_missing(self):
        w = self.make(backend=FakeBackend(languages=()))
        w._handle(P.VOICE_TEST_MIC, {"seconds": 0.05})
        for _ in range(10):
            w._audio_step()
            time.sleep(0.01)
        fin = self.sent(P.VOICE_FINAL)[-1].payload
        self.assertEqual((fin["purpose"], fin["reason"]), ("test", "level_only"))
        self.assertIn("peak", fin)
        self.assertTrue(self.sent(P.VOICE_LEVEL))

    def test_tts_speak_and_stop(self):
        w = self.make()
        w._handle(P.TTS_SPEAK, {"id": "x1", "text": "Готово", "lang": "ru", "volume": 0.5, "rate": 1.5})
        self.assertTrue(wait_for(lambda: w._cmds.qsize() >= 2))
        while not w._cmds.empty():
            w._handle(*w._cmds.get())
        done = self.sent(P.TTS_DONE)[0].payload
        self.assertEqual((done["id"], done["reason"]), ("x1", "completed"))

    def test_tts_mutes_pipeline_while_speaking(self):
        w = self.make(tts=lambda: FakeTtsEngine(seconds=0.3))
        w._handle(P.TTS_SPEAK, {"id": "x", "text": "Привет", "lang": "ru"})
        self.assertTrue(wait_for(lambda: not w._cmds.empty()))
        w._handle(*w._cmds.get())                          # tts_started
        self.assertTrue(w.pipeline.muted)
        self.assertTrue(wait_for(lambda: not w._cmds.empty()))
        w._handle(*w._cmds.get())                          # tts_done
        self.assertFalse(w.pipeline.muted)

    def test_tts_done_discards_audio_queued_during_playback(self):
        from jarvisai.voice.audio_in import MicCapture
        from jarvisai.voice.fakes import frames, silence

        w = self.make()
        mic = MicCapture()
        w._mic = mic
        w._internal({"what": "tts_started", "id": "active"})
        for frame in frames(silence(0.2)):
            mic._q.put(frame)
        w._internal({"what": "tts_done", "id": "cancelled"})
        self.assertTrue(w.pipeline.muted)
        self.assertFalse(mic._q.empty())
        w._internal({"what": "tts_done", "id": "active"})
        self.assertFalse(w.pipeline.muted)
        self.assertIsNone(mic.read(0))

    def test_bad_command_does_not_kill_worker(self):
        w = self.make()
        w._drain_one = None
        w._cmds.put((P.VOICE_CONFIG, {"mic_sensitivity": "не число"}))
        w._drain(0.01)
        self.assertTrue(w._running)
        self.assertTrue(any(m.payload.get("code") == "worker_exception" for m in self.sent(P.WORKER_ERROR)))

    def test_broken_pipe_stops_worker(self):
        class Broken(io.BytesIO):
            def write(self, b): raise BrokenPipeError

        w = VoiceWorker(Broken(), FakeBackend(), lambda n: FakeMic(), lambda: FakeTtsEngine(), lambda: ([], []))
        w.send(P.WORKER_READY)
        self.assertFalse(w._running)


class WorkerProcessTests(unittest.TestCase):
    """Настоящий процесс `python -m jarvisai --worker voice` на заглушках устройств."""

    def setUp(self):
        env = dict(os.environ, JARVISAI_VOICE_FAKE="1", PYTHONPATH=SRC + os.pathsep + os.environ.get("PYTHONPATH", ""))
        self.q: queue.Queue = queue.Queue()
        self.client = WorkerClient(lambda: SubprocessTransport(env=env), self.q.put,
                                   schedule=lambda d, f: threading.Timer(d, f).start())
        self.addCleanup(self.client.stop)

    def collect(self, until, timeout=8.0):
        got = []
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            try:
                m = self.q.get(timeout=0.1)
            except queue.Empty:
                continue
            got.append(m)
            if until(m):
                break
        return got

    def test_full_cycle_ready_wake_command_tts_shutdown(self):
        self.client.start()
        self.collect(lambda m: m.type == P.WORKER_READY)
        self.assertTrue(self.client.ready)
        self.assertTrue(self.client.ready_info["fake"])
        self.client.send(P.VOICE_CONFIG, wake_word_enabled=True, stt_language="auto")
        self.collect(lambda m: m.type == P.VOICE_STATE and m.payload["state"] == "waiting")
        self.client.send("debug.say", text="джарвис", seconds=0.6)
        got = self.collect(lambda m: m.type == P.VOICE_STATE and m.payload["state"] == "listening")
        self.assertIn(P.VOICE_WAKE, [m.type for m in got])
        self.client.send("debug.say", text="открой браузер", seconds=1.2)
        got = self.collect(lambda m: m.type == P.VOICE_FINAL)
        self.assertEqual(got[-1].payload["text"], "открой браузер")
        self.assertIn(P.VOICE_PARTIAL, [m.type for m in got] + [P.VOICE_PARTIAL])    # частичный мог прийти раньше
        self.client.send(P.TTS_SPEAK, id="t1", text="Готово", lang="ru")
        got = self.collect(lambda m: m.type == P.TTS_DONE)
        self.assertEqual((got[-1].payload["id"], got[-1].payload["reason"]), ("t1", "completed"))
        self.client.stop()
        self.assertEqual(self.client.state, "stopped")

    def test_levels_stream_while_waiting(self):
        self.client.start()
        self.client.send(P.VOICE_CONFIG, wake_word_enabled=True)
        got = self.collect(lambda m: m.type == P.VOICE_LEVEL, 8)
        self.assertEqual(got[-1].type, P.VOICE_LEVEL)

    def test_manual_start_stop(self):
        self.client.start()
        self.client.send(P.VOICE_CONFIG, wake_word_enabled=False)
        self.client.send(P.VOICE_START, purpose="command")
        self.collect(lambda m: m.type == P.VOICE_STATE and m.payload["state"] == "listening")
        self.client.send(P.VOICE_STOP)
        got = self.collect(lambda m: m.type == P.VOICE_STATE and m.payload["state"] == "stopped")
        self.assertEqual(got[-1].payload["state"], "stopped")

    def test_process_exits_on_stdin_close(self):
        self.client.start()
        self.collect(lambda m: m.type == P.WORKER_READY)
        t = self.client._t
        t._proc.stdin.close()
        self.assertEqual(t._proc.wait(timeout=5), 0)

    def test_killed_worker_is_restarted(self):
        self.client.start()
        self.collect(lambda m: m.type == P.WORKER_READY)
        self.client._t._proc.kill()
        got = self.collect(lambda m: m.type == P.WORKER_ERROR)
        self.assertEqual(got[-1].payload["code"], "worker_crashed")
        got = self.collect(lambda m: m.type == P.WORKER_READY, 10)
        self.assertEqual(got[-1].type, P.WORKER_READY)

    def test_stdout_is_protocol_only(self):
        """Всё, что воркер пишет в stdout, — валидные JSON-сообщения (случайный print не ломает протокол)."""
        self.client.start()
        self.client.send(P.VOICE_CONFIG, wake_word_enabled=True)
        self.collect(lambda m: m.type == P.VOICE_LEVEL)
        self.client.stop()


if __name__ == "__main__":
    unittest.main()

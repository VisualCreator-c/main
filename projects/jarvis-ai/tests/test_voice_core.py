"""Тесты голосовой логики этапа 4 без устройств: VAD, wake-word, STT (заглушка и заглушка модуля vosk),
конвейер, TTS (выбор голоса, сервис), аудиовход (заглушка sounddevice), горячие клавиши."""
from __future__ import annotations

import json
import queue
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path

import numpy as np

from jarvisai.voice import hotkey as hk
from jarvisai.voice import stt as sttmod
from jarvisai.voice import tts as ttsmod
from jarvisai.voice import wake as wakemod
from jarvisai.voice.audio_in import (MicCapture, MicError, Resampler, classify_error, list_devices,
                                     resolve_device)
from jarvisai.voice.fakes import (FakeBackend, FakeTtsEngine, frames, make_result, silence, speech_like)
from jarvisai.voice.pipeline import PipelineConfig, SttUnavailable, VoicePipeline
from jarvisai.voice.stt import SttResult, Word
from jarvisai.voice.vad import Vad, input_gain, level_from_db, margin_db


def run_audio(pipe: VoicePipeline, *chunks: np.ndarray):
    evs = []
    for c in chunks:
        for f in frames(c):
            evs += pipe.feed(f)
    return [e for e in evs if e.kind != "level"]


class VadTests(unittest.TestCase):
    def _events(self, vad, audio):
        out = []
        for f in frames(audio):
            evs, _ = vad.process(f)
            out += [e.kind for e in evs]
        return out

    def test_speech_detected_and_ends(self):
        v = Vad(0.5)
        ev = self._events(v, np.concatenate([silence(1.0), speech_like(1.0), silence(1.5)]))
        self.assertEqual(ev, ["start", "end"])

    def test_silence_never_triggers(self):
        self.assertEqual(self._events(Vad(0.5), silence(5.0)), [])

    def test_low_frequency_hum_is_not_speech(self):
        t = np.arange(16000 * 3) / 16000
        hum = (np.sin(2 * np.pi * 50 * t) * 0.3 * 32767).astype(np.int16)     # громкий гул 50 Гц
        self.assertEqual(self._events(Vad(1.0), np.concatenate([silence(0.5), hum])), [])

    def test_short_click_ignored(self):
        click = np.zeros(16000, np.int16)
        click[8000:8100] = 20000
        self.assertEqual(self._events(Vad(0.5), np.concatenate([silence(1.0), click, silence(1.0)])), [])

    def test_sensitivity_changes_threshold(self):
        self.assertGreater(margin_db(0.0), margin_db(1.0))
        quiet = speech_like(1.0, amp=0.03)           # тихая речь (≈ −44 дБ)
        strict, loose = Vad(0.0), Vad(1.0)
        a = self._events(strict, np.concatenate([silence(1.0), quiet, silence(1.5)]))
        b = self._events(loose, np.concatenate([silence(1.0), quiet, silence(1.5)]))
        self.assertLessEqual(len(a), len(b))
        self.assertGreater(len(b), 0)

    def test_noise_floor_adapts_to_steady_noise(self):
        v = Vad(0.5)
        noise = silence(6.0, noise=0.03, seed=3)
        self.assertEqual(self._events(v, noise), [])   # ровный шум становится фоном, а не речью

    def test_gain_and_level(self):
        self.assertAlmostEqual(input_gain(0.5), 1.0)
        self.assertLess(input_gain(0.0), 1.0)
        self.assertGreater(input_gain(1.0), 3.0)
        self.assertEqual(level_from_db(-90), 0.0)
        self.assertEqual(level_from_db(0), 1.0)


class WakeTests(unittest.TestCase):
    def m(self, thr=0.5, mode="grammar", lang="ru"):
        return wakemod.WakeMatcher(lang, thr, mode)

    def test_variants_both_languages(self):
        self.assertIsNotNone(self.m().match(make_result("джарвис")))
        self.assertIsNotNone(self.m(lang="en").match(make_result("jarvis", "en")))

    def test_filler_before_is_ok(self):
        self.assertIsNotNone(self.m().match(make_result("эй джарвис")))
        self.assertIsNotNone(self.m(lang="en").match(make_result("hey jarvis", "en")))
        self.assertIsNotNone(self.m().match(make_result("[unk] джарвис")))

    def test_greeting_before_wake_word_is_allowed(self):
        hit = self.m().match(make_result("а привет джарвис"))
        self.assertIsNotNone(hit)
        self.assertEqual(hit.word, "джарвис")

    def test_hyphenated_and_separated_wake_stutter_is_allowed(self):
        self.assertIsNotNone(self.m().match(make_result("дж-джарвис")))
        self.assertIsNotNone(self.m().match(make_result("дж джарвис")))

    def test_filler_alone_never_matches_fuzzy_wake_word(self):
        matcher = self.m(mode="free")
        self.assertIsNone(matcher.match(make_result("эй")))
        info = matcher.diagnose(make_result("эй"))
        self.assertEqual(info["tokens"][0]["decision"], "filler")

    def test_word_deep_in_sentence_rejected(self):
        self.assertIsNone(self.m().match(make_result("вчера смотрел фильм про джарвис")))
        self.assertIsNone(self.m().match(make_result("я думаю джарвис")))

    def test_low_confidence_rejected_and_threshold_matters(self):
        r = make_result("джарвис", conf=0.6)
        self.assertIsNotNone(self.m(0.2).match(r))
        self.assertIsNone(self.m(0.9).match(r))

    def test_unrelated_speech_rejected(self):
        self.assertIsNone(self.m().match(make_result("включи музыку")))
        self.assertIsNone(self.m().match(SttResult()))

    def test_free_mode_fuzzy(self):
        self.assertIsNotNone(self.m(mode="free").match(make_result("джарвис")))
        self.assertIsNotNone(self.m(0.3, mode="free").match(make_result("джервис")))   # похожее произношение
        self.assertIsNone(self.m(mode="free").match(make_result("дарвин")))
        joined = SttResult("джар вис", 0.95, (Word("джар", .95, 0, .3), Word("вис", .95, .3, .6)), "ru")
        self.assertIsNotNone(self.m(0.3, mode="free").match(joined))

    def test_grammar_mode_is_exact(self):
        self.assertIsNone(self.m(mode="grammar").match(make_result("джервисс")))

    def test_mode_choice_by_vocabulary(self):
        self.assertEqual(wakemod.choose_mode("ru", None)[0], "free")
        self.assertEqual(wakemod.choose_mode("ru", {"привет"})[0], "free")
        mode, variants = wakemod.choose_mode("ru", {"джарвис", "привет"})
        self.assertEqual((mode, variants), ("grammar", ["джарвис"]))
        self.assertEqual(json.loads(wakemod.grammar_json(variants)), ["джарвис", "[unk]"])

    def test_dynamic_grammar_is_used_when_small_model_has_no_words_txt(self):
        mode, variants = wakemod.choose_mode("en", None, dynamic_grammar=True)
        self.assertEqual(mode, "grammar")
        self.assertEqual(variants, ["jarvis", "jarvice", "jervis"])
        self.assertEqual(wakemod.choose_mode("en", None, dynamic_grammar=False), ("free", []))

    def test_known_vocabulary_overrides_dynamic_grammar(self):
        # If a readable word list proves the wake words absent, don't pass unusable grammar terms.
        self.assertEqual(
            wakemod.choose_mode("en", {"hello", "browser"}, dynamic_grammar=True),
            ("free", []),
        )

    def test_threshold_mapping(self):
        self.assertLess(wakemod.min_conf(0.0), wakemod.min_conf(1.0))

    def test_diagnostics_expose_transcript_tokens_and_match_scores(self):
        matcher = self.m(mode="free")
        result = make_result("эй джарвис открой браузер", conf=0.93)
        hit, info = matcher.match_with_diagnostics(result)
        self.assertIsNotNone(hit)
        self.assertEqual(info["transcript"], result.text)
        self.assertTrue(info["matched"])
        self.assertEqual(info["decision"], "matched")
        self.assertEqual(info["tokens"][1]["normalized"], "джарвис")
        self.assertEqual(info["tokens"][1]["closest_variant"], "джарвис")
        self.assertEqual(info["tokens"][1]["similarity"], 1.0)
        self.assertEqual(info["tokens"][1]["decision"], "accepted")

    def test_diagnostics_explain_low_confidence_and_wrong_position(self):
        low = self.m(thr=0.9, mode="free").diagnose(make_result("джарвис", conf=0.6))
        self.assertFalse(low["matched"])
        self.assertEqual(low["decision"], "below_confidence_threshold")
        deep = self.m(mode="free").diagnose(make_result("открой браузер джарвис"))
        self.assertFalse(deep["matched"])
        self.assertEqual(deep["decision"], "wake_word_not_at_start")

    def test_language_specific_wake_variants(self):
        en = self.m(lang="en", mode="free")
        info = en.diagnose(make_result("джарвис", "ru"))
        self.assertFalse(info["matched"])
        self.assertEqual(info["tokens"][0]["closest_variant"], "")

    def test_observed_russian_vosk_confusion_garris_with_command_context(self):
        # Real Windows wake diagnostic: Vosk heard "гаррис разверни окно";
        # the first token had 0.502 confidence and the complete phrase 0.834.
        result = SttResult("гаррис разверни окно", 0.834, (
            Word("гаррис", 0.502, 0.0, 0.32),
            Word("разверни", 1.0, 0.34, 0.82),
            Word("окно", 1.0, 0.84, 1.16),
        ), "ru")
        hit, info = self.m(mode="free").match_with_diagnostics(result)
        self.assertIsNotNone(hit)
        self.assertEqual(hit.word, "джарвис")
        self.assertAlmostEqual(hit.end, 0.32)
        self.assertEqual(info["tokens"][0]["method"], "phonetic_alias")
        self.assertEqual(info["tokens"][0]["decision"], "accepted")

    def test_observed_russian_vosk_confusion_harris_with_command_context(self):
        result = SttResult("харрис открой браузер", 0.90, (
            Word("харрис", 0.70, 0.0, 0.31),
            Word("открой", 0.90, 0.33, 0.70),
            Word("браузер", 0.95, 0.72, 1.10),
        ), "ru")
        hit = self.m(mode="free").match(result)
        self.assertIsNotNone(hit)
        self.assertEqual(hit.word, "джарвис")

    def test_russian_phonetic_alias_without_command_needs_strong_confidence(self):
        weak = SttResult("гаррис", 0.70, (Word("гаррис", 0.70, 0.0, 0.32),), "ru")
        strong = SttResult("гаррис", 0.90, (Word("гаррис", 0.90, 0.0, 0.32),), "ru")
        matcher = self.m(mode="free")
        self.assertIsNone(matcher.match(weak))
        self.assertIsNotNone(matcher.match(strong))

    def test_english_observed_phrase_confusion_requires_command_context(self):
        result = SttResult("god of us open the browser", 0.779, (
            Word("god", 0.80, 0.0, 0.18),
            Word("of", 0.75, 0.19, 0.30),
            Word("us", 0.72, 0.31, 0.52),
            Word("open", 0.90, 0.55, 0.82),
            Word("the", 0.90, 0.83, 0.93),
            Word("browser", 0.90, 0.94, 1.30),
        ), "en")
        hit, info = self.m(lang="en", mode="free").match_with_diagnostics(result)
        self.assertIsNotNone(hit)
        self.assertEqual(hit.word, "jarvis")
        self.assertAlmostEqual(hit.end, 0.52)
        self.assertEqual(info["tokens"][0]["method"], "phrase_alias")

        alone = SttResult("god of us", 0.78, result.words[:3], "en")
        self.assertIsNone(self.m(lang="en", mode="free").match(alone))


class SttTests(unittest.TestCase):
    def test_parse_vosk_json(self):
        raw = json.dumps({"text": "открой браузер", "result": [
            {"word": "открой", "conf": 0.9, "start": 0.1, "end": 0.5},
            {"word": "браузер", "conf": 0.7, "start": 0.6, "end": 1.0}]})
        r = sttmod.parse_vosk_json(raw, "ru")
        self.assertEqual(r.text, "открой браузер")
        self.assertAlmostEqual(r.conf, 0.8)
        self.assertEqual(len(r.words), 2)
        self.assertTrue(sttmod.parse_vosk_json("мусор", "ru").empty)
        self.assertTrue(sttmod.parse_vosk_json('{"text": "[unk]"}', "ru").empty)

    def test_choose_best_prefers_primary_on_ties(self):
        ru, en = make_result("привет", "ru", 0.80), make_result("hello", "en", 0.84)
        self.assertEqual(sttmod.choose_best({"ru": ru, "en": en}, "ru").lang, "ru")
        en2 = make_result("open browser", "en", 0.95)
        self.assertEqual(sttmod.choose_best({"ru": make_result("откройб", "ru", 0.5), "en": en2}, "ru").lang, "en")

    def test_find_model_dir_and_vocabulary(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            m = root / "vosk-model-small-ru-0.22"
            (m / "am").mkdir(parents=True)
            (m / "graph").mkdir()
            (m / "graph" / "words.txt").write_text("<eps> 0\nджарвис 1\nпривет 2\n", encoding="utf-8")
            (m / "graph" / "Gr.fst").touch()
            (m / "graph" / "HCLr.fst").touch()
            (root / "vosk-model-small-en-us-0.15").mkdir()          # без «am» — не модель
            self.assertEqual(sttmod.find_model_dir("ru", [root]), m)
            self.assertIsNone(sttmod.find_model_dir("en", [root]))
            self.assertIn("джарвис", sttmod.load_vocabulary(m))
            backend = sttmod.VoskBackend([root])
            self.assertEqual(backend.available_languages(), ["ru"])
            self.assertIn("привет", backend.vocabulary("ru"))
            self.assertTrue(backend.supports_dynamic_grammar("ru"))

    def test_vosk_backend_with_stub_module(self):
        calls = []

        class Rec:
            def __init__(self, model, rate, grammar=None):
                calls.append((model.path, rate, grammar))
                self.n = 0

            def SetWords(self, v): calls.append(("words", v))
            def AcceptWaveform(self, b): self.n += 1; return self.n % 3 == 0
            def PartialResult(self): return json.dumps({"partial": "откр"})
            def Result(self): return json.dumps({"text": "открой", "result": [{"word": "открой", "conf": 1.0}]})
            def FinalResult(self): return json.dumps({"text": "хром", "result": [{"word": "хром", "conf": 0.9}]})
            def Reset(self): calls.append("reset")

        stub = types.SimpleNamespace(Model=lambda p: types.SimpleNamespace(path=p), KaldiRecognizer=Rec,
                                     SetLogLevel=lambda n: None)
        with tempfile.TemporaryDirectory() as d:
            m = Path(d) / "vosk-model-small-ru-0.22"
            (m / "am").mkdir(parents=True)
            (m / "graph").mkdir()
            (m / "graph" / "Gr.fst").touch()
            (m / "graph" / "HCLr.fst").touch()
            b = sttmod.VoskBackend([Path(d)], vosk_module=stub)
            self.assertTrue(b.supports_dynamic_grammar("ru"))
            rec = b.recognizer("ru", ["джарвис", "[unk]"])
            self.assertIn("ru", b.loaded())
            self.assertEqual(calls[0][1], 16000)
            self.assertEqual(json.loads(calls[0][2]), ["джарвис", "[unk]"])
            self.assertFalse(rec.accept(b"\0\0"))
            self.assertEqual(rec.partial(), "откр")
            self.assertEqual(rec.final().text, "хром")
            self.assertIn("reset", calls)
            with self.assertRaises(FileNotFoundError):
                b.load("en")

    def test_model_pool_unloads_idle(self):
        t = [0.0]
        be = FakeBackend()
        pool = sttmod.ModelPool(be, clock=lambda: t[0])
        pool.get("ru")
        pool.get("en")
        pool.pinned = {"ru"}
        t[0] = 200
        self.assertEqual(pool.maintain(), ["en"])
        self.assertEqual(be.loaded(), ["ru"])


class PipelineTests(unittest.TestCase):
    def make(self, **cfg):
        be = FakeBackend(vocabulary={"джарвис", "jarvis"})
        return be, VoicePipeline(be, PipelineConfig(**cfg))

    def test_wake_uses_dynamic_grammar_when_words_txt_is_missing(self):
        be = FakeBackend(vocabulary=None)
        be.supports_dynamic_grammar = lambda _lang: True
        p = VoicePipeline(be, PipelineConfig(stt_language="en"))
        p.start_wake()
        self.assertEqual(
            be.created[0],
            ("en", ("jarvis", "jarvice", "jervis", "stop", "[unk]")),
        )

    def test_wake_vad_is_more_sensitive_than_command_vad(self):
        be, p = self.make(sensitivity=0.5)
        p.start_wake()
        run_audio(p, silence(0.6))
        self.assertAlmostEqual(p.vad.margin, margin_db(0.7))
        self.assertLess(p.vad.margin, margin_db(0.5))
        p.start_manual()
        self.assertAlmostEqual(p.vad.margin, margin_db(0.65))

    def test_wake_then_command(self):
        be, p = self.make()
        p.start_wake()
        be.script.say("джарвис")
        evs = run_audio(p, silence(1), speech_like(0.6), silence(1.0))
        self.assertEqual([e.kind for e in evs], ["wake", "state", "wake_idle"])
        be.script.say("открой браузер")
        evs = run_audio(p, speech_like(1.4), silence(1.5))
        kinds = [e.kind for e in evs]
        self.assertIn("partial", kinds)
        final = next(e for e in evs if e.kind == "final")
        self.assertEqual(final.data["text"], "открой браузер")
        self.assertEqual(p.state, "waiting")

    def test_background_speech_does_not_wake(self):
        be, p = self.make()
        p.start_wake()
        be.script.say("сегодня в новостях сообщили о погоде")
        evs = run_audio(p, silence(1), speech_like(2.5), silence(1.0))
        self.assertEqual([e.kind for e in evs if e.kind != "state"], [])
        self.assertEqual(p.state, "waiting")

    def test_no_recognizer_audio_while_idle_silence(self):
        be, p = self.make()
        p.start_wake()
        created = len(be.created)
        run_audio(p, silence(5))
        self.assertEqual(len(be.created), created)      # в тишине распознаватель не получает звук и не пересоздаётся

    def test_cooldown_blocks_second_wake(self):
        be, p = self.make(cooldown=3.0)
        p.start_wake()
        be.script.say("джарвис")
        run_audio(p, silence(1), speech_like(0.5), silence(1.0))   # wake → listening
        be.script.say("громче")
        run_audio(p, speech_like(0.6), silence(1.5))                # команда
        be.script.say("джарвис")
        evs = run_audio(p, speech_like(0.5), silence(1.0))          # сразу снова: внутри cooldown
        self.assertNotIn("wake", [e.kind for e in evs])

    def test_wake_and_command_in_one_breath(self):
        be, p = self.make()
        p.start_wake()
        be.script.say("джарвис открой браузер")     # это «услышит» распознаватель wake-word
        be.script.say("открой браузер")             # а это — распознаватель команды по хвосту той же фразы
        evs = run_audio(p, silence(1), speech_like(2.2), silence(1.5))
        kinds = [e.kind for e in evs]
        self.assertIn("wake", kinds)
        self.assertIn("final", kinds)
        self.assertEqual(p.state, "waiting")

    def test_manual_start_no_wake(self):
        be, p = self.make(wake_enabled=False)
        p.start_manual()
        be.script.say("сделай громче")
        evs = run_audio(p, silence(0.5), speech_like(1.2), silence(1.5))
        final = next(e for e in evs if e.kind == "final")
        self.assertEqual(final.data["text"], "сделай громче")
        self.assertEqual(p.state, "stopped")

    def test_start_timeout(self):
        be, p = self.make(wake_enabled=False, start_timeout=2.0)
        p.start_manual()
        evs = run_audio(p, silence(3.0))
        t = next(e for e in evs if e.kind == "timeout")
        self.assertEqual(t.data["reason"], "no_speech")

    def test_muted_during_tts_and_guard(self):
        be, p = self.make()
        p.start_wake()
        p.set_muted(True, "Это Джарвис")
        be.script.say("джарвис")
        evs = run_audio(p, speech_like(1.0), silence(1.0))
        self.assertEqual([e.kind for e in evs], [])
        p.set_muted(False)
        be.script.say("джарвис")
        evs = run_audio(p, speech_like(0.3), silence(1.0))           # внутри охранного хвоста
        self.assertNotIn("wake", [e.kind for e in evs])

    def test_muting_discards_buffered_wake_audio_without_consuming_a_phrase(self):
        be, p = self.make()
        p.start_wake()
        p.set_muted(True)
        run_audio(p, speech_like(0.4))
        self.assertGreater(p._wake_rec._loud, 0)
        queued_before = len(be.script._q)
        p.set_muted(False)
        self.assertEqual(p._wake_rec._loud, 0)
        self.assertEqual(len(be.script._q), queued_before)

    def test_wake_and_exact_stop_commands_interrupt_playback(self):
        be = FakeBackend(vocabulary=None)
        be.supports_dynamic_grammar = lambda _lang: True
        p = VoicePipeline(be, PipelineConfig(stt_language="ru"))
        p.start_wake()
        grammar = be.created[0][1]
        self.assertIn("стоп", grammar)
        p.set_muted(True, "Открываю браузер")
        be.script.say("джарвис")
        heard = run_audio(p, silence(.5), speech_like(.6), silence(1.2))
        wake = next(e for e in heard if e.kind == "wake")
        self.assertTrue(wake.data["interrupt"])
        self.assertEqual(p.state, "waiting")
        for words in ("Остановись", "Стоп", "Отстань", "Стопэ", "Иди нахуй",
                      "Завались", "Отвали", "Завали ебало"):
            with self.subTest(words=words):
                be.script.say(words)
                events = run_audio(p, silence(.5), speech_like(.8), silence(1.2))
                self.assertIn("emergency_stop", [e.kind for e in events])
        be.script.say("скажи стоп пожалуйста")
        notifications = run_audio(p, silence(.5), speech_like(1), silence(1.2))
        self.assertNotIn("emergency_stop", [e.kind for e in notifications])

    def test_stop_during_tts_without_passive_wake(self):
        be, p = self.make(wake_enabled=False)
        p.set_muted(True, "Секунду")
        p.prepare_playback_interrupt()
        be.script.say("Джарвис")
        self.assertNotIn("wake", [e.kind for e in run_audio(p, speech_like(.7), silence(1))])
        be.script.say("отвали")
        self.assertIn("emergency_stop", [e.kind for e in run_audio(p, speech_like(.7), silence(1))])

    def test_auto_language_falls_back_to_english(self):
        be, p = self.make(wake_enabled=False, ui_language="ru")
        p.start_manual()
        be.script.say("open the browser", "en", 0.9)
        # основной (ru) распознаватель заглушки «слышит» то же, что в скрипте; проверим, что при низкой
        # уверенности итог — лучший из двух языков и что вторая модель загружена по требованию
        be.script._q.insert(0, make_result("откройб раузер", "ru", 0.4))
        evs = run_audio(p, speech_like(1.2), silence(1.5))
        self.assertIn("en", be.loaded())
        self.assertEqual(next(e for e in evs if e.kind == "final").data["lang"], "en")

    def test_forced_language_never_loads_second_model(self):
        be, p = self.make(wake_enabled=False, stt_language="ru")
        p.start_manual()
        be.script.say("привет", "ru", 0.3)
        run_audio(p, speech_like(1.0), silence(1.5))
        self.assertNotIn("en", be.loaded())

    def test_missing_models(self):
        p = VoicePipeline(FakeBackend(languages=()))
        with self.assertRaises(SttUnavailable):
            p.start_wake()
        with self.assertRaises(SttUnavailable):
            p.start_manual()

    def test_forced_language_without_model(self):
        p = VoicePipeline(FakeBackend(languages=("ru",)), PipelineConfig(stt_language="en", wake_enabled=False))
        with self.assertRaises(SttUnavailable):
            p.start_manual()

    def test_levels_emitted(self):
        be, p = self.make()
        p.start_wake()
        evs = []
        for f in frames(speech_like(0.5)):
            evs += p.feed(f)
        lv = [e.data["level"] for e in evs if e.kind == "level"]
        self.assertTrue(lv and max(lv) > 0.3)


class AudioInTests(unittest.TestCase):
    class FakeSd:
        """Заглушка sounddevice: список устройств и поток, в который тест подаёт блоки."""

        def __init__(self, devices=None, fail_rates=(), error=None):
            self.default = types.SimpleNamespace(device=(1, 2))
            self._devices = devices if devices is not None else [
                {"name": "Out", "max_input_channels": 0, "max_output_channels": 2, "default_samplerate": 48000.0},
                {"name": "Mic A", "max_input_channels": 1, "max_output_channels": 0, "default_samplerate": 48000.0},
                {"name": "Mic A", "max_input_channels": 1, "max_output_channels": 0, "default_samplerate": 48000.0},
                {"name": "USB Mic Long Name 1234567890", "max_input_channels": 2, "max_output_channels": 0,
                 "default_samplerate": 44100.0}]
            self.fail_rates, self.error = set(fail_rates), error
            self.streams = []

        def query_devices(self, idx=None):
            return self._devices if idx is None else self._devices[idx]

        def InputStream(self, **kw):
            if self.error:
                raise self.error
            if kw["samplerate"] in self.fail_rates:
                raise RuntimeError("Invalid sample rate [PaErrorCode -9997]")
            s = types.SimpleNamespace(kw=kw, started=False, closed=False)
            s.start = lambda: setattr(s, "started", True)
            s.stop = lambda: None
            s.close = lambda: setattr(s, "closed", True)
            self.streams.append(s)
            return s

    def test_list_devices_dedup_and_default(self):
        devs = list_devices("input", self.FakeSd())
        self.assertEqual([d.name for d in devs], ["Mic A", "USB Mic Long Name 1234567890"])
        self.assertTrue(devs[0].default)
        self.assertEqual([d.name for d in list_devices("output", self.FakeSd())], ["Out"])

    def test_resolve_by_name_and_truncated_name(self):
        devs = list_devices("input", self.FakeSd())
        self.assertEqual(resolve_device("mic a", devs).name, "Mic A")
        self.assertEqual(resolve_device("USB Mic Long Name 12345", devs).index, 3)       # обрезанное MME-имя
        self.assertIsNone(resolve_device("Нет такого", devs))
        self.assertIsNone(resolve_device(None, devs))

    def test_capture_delivers_frames(self):
        sd = self.FakeSd()
        mic = MicCapture(None, sd)
        mic.open()
        cb = sd.streams[0].kw["callback"]
        data = (np.ones((960, 1), np.float32) * 0.1)
        cb(data, 960, None, None)
        f = mic.read(0.1)
        self.assertEqual(len(f), 320)
        self.assertEqual(f.dtype, np.int16)
        self.assertTrue(abs(int(f[0]) - 3277) < 3)
        mic.close()
        self.assertTrue(sd.streams[0].closed)

    def test_fallback_to_native_rate_with_resampling(self):
        sd = self.FakeSd(fail_rates=(16000,))
        mic = MicCapture("USB Mic Long Name 1234567890", sd)
        mic.open()
        self.assertEqual(sd.streams[0].kw["samplerate"], 44100)
        cb = sd.streams[0].kw["callback"]
        cb(np.zeros((int(320 * 44100 / 16000) * 3, 1), np.float32), 0, None, None)
        got = 0
        while mic.read(0.01) is not None:
            got += 1
        self.assertGreaterEqual(got, 2)

    def test_errors_are_classified(self):
        self.assertEqual(MicCapture(None, self.FakeSd(devices=[])).__class__.__name__, "MicCapture")
        with self.assertRaises(MicError) as c:
            MicCapture(None, self.FakeSd(devices=[])).open()
        self.assertEqual(c.exception.code, "mic_not_found")
        with self.assertRaises(MicError) as c:
            MicCapture("нет", self.FakeSd()).open()
        self.assertEqual(c.exception.code, "mic_not_found")
        with self.assertRaises(MicError) as c:
            MicCapture(None, self.FakeSd(error=PermissionError("Access is denied"))).open()
        self.assertEqual(c.exception.code, "mic_denied")
        self.assertEqual(classify_error(RuntimeError("Device busy")).code, "mic_busy")
        self.assertEqual(classify_error(RuntimeError("weird")).code, "mic_error")

    def test_missing_portaudio_is_a_clean_mic_error(self):
        import sys
        saved = sys.modules.get("sounddevice")
        sys.modules["sounddevice"] = None            # импорт даст ImportError
        try:
            with self.assertRaises(MicError) as c:
                list_devices("input")
            self.assertEqual(c.exception.code, "mic_error")
            with self.assertRaises(MicError):
                MicCapture(None).open()
        finally:
            if saved is None:
                sys.modules.pop("sounddevice", None)
            else:
                sys.modules["sounddevice"] = saved

    def test_lost_detection(self):
        t = [0.0]
        sd = self.FakeSd()
        mic = MicCapture(None, sd, clock=lambda: t[0])
        mic.open()
        self.assertFalse(mic.lost)
        t[0] = 5.0
        self.assertTrue(mic.lost)

    def test_resampler_length_and_tone(self):
        r = Resampler(48000, 16000)
        t = np.arange(48000) / 48000
        x = np.sin(2 * np.pi * 440 * t).astype(np.float32)
        out = np.concatenate([r.process(x[i:i + 960]) for i in range(0, 48000, 960)])
        self.assertTrue(abs(len(out) - 16000) <= 3)
        self.assertGreater(float(np.abs(out).max()), 0.8)
        self.assertEqual(len(Resampler(16000, 16000).process(x[:100])), 100)


class TtsTests(unittest.TestCase):
    def test_pack_selection_and_fallback_use_current_entitlement(self):
        from jarvisai.licensing.tiers import Tier
        system = ttsmod.VoiceInfo("microsoft", "Microsoft Irina", "ru")
        premium = ttsmod.VoiceInfo(r"Tokens\RHVoice\Irina", "Irina", "ru")
        class Driver(FakeTtsEngine):
            def speak(self, text):
                if self.voice_id == premium.id and text == "fail":
                    raise RuntimeError("selected pack unavailable")
                return super().speak(text)
        driver = Driver([system, premium], seconds=0)
        done = queue.Queue()
        service = ttsmod.TtsService(lambda: driver, lambda i: None,
                                    lambda i, r, e: done.put(r), lambda c, m: None)
        service.start()
        self.addCleanup(service.shutdown)
        self.assertTrue(service.wait_ready(2))
        for tier, phrase, expected in [(Tier.MAX, "ok", premium.id), (Tier.PRO, "ok", premium.id),
                                       (Tier.FREE, "ok", system.id), (Tier.MAX, "fail", system.id)]:
            service.speak(ttsmod.SpeakJob("test", phrase, "ru", voice=premium.id, tier=tier))
            self.assertEqual(done.get(timeout=2), "completed")
            self.assertEqual(driver.spoken[-1]["voice"], expected)

    def test_rhvoice_pack_entitlements_and_dmitri_removal(self):
        from jarvisai.licensing.tiers import Tier

        for lang, names in (("ru", {"Irina": Tier.PRO, "Anna": Tier.MAX}),
                            ("en", {"CLB": Tier.PRO, "Alan": Tier.PRO, "BDL": Tier.MAX, "SLT": Tier.MAX})):
            for name, tier in names.items():
                self.assertEqual(ttsmod.VOICE_PACKS[lang][name], tier)
                self.assertEqual(ttsmod.voice_tier(r"Tokens\RHVoice" + "\\" + name, lang), tier)
        self.assertNotIn("Dmitri Neural", ttsmod.VOICE_PACKS["ru"])
        self.assertNotIn("piper:ru_RU-dmitri-medium", ttsmod.NEURAL_BY_TOKEN)

    def test_added_rhvoice_packs_keep_free_access_and_piper_packs_require_pro(self):
        from jarvisai.licensing.tiers import Tier

        for name in ("Artemiy", "Tatiana", "Victoria", "Mikhail"):
            with self.subTest(name=name):
                token = "Tokens\\RHVoice\\" + name
                self.assertEqual(ttsmod.voice_pack_name(token, "ru"), name)
                self.assertEqual(ttsmod.voice_tier(token, "ru"), Tier.FREE)
                url = ttsmod.pack_download_url("ru", name)
                self.assertEqual(url, "https://rhvoice.su/downloads/?type=sapi&voice=" + name.lower())
        for model in ("en_GB-alba-medium", "en_GB-cori-high", "en_US-ljspeech-high"):
            self.assertEqual(ttsmod.voice_tier("piper:" + model, "en"), Tier.PRO)

    def test_rhvoice_rules_are_written_once_without_overwriting_user_data(self):
        with tempfile.TemporaryDirectory() as root:
            roamed = Path(root)
            ttsmod.install_rhvoice_dictionary(roamed)
            path = roamed / "RHVoice" / "dicts" / "Russian" / "JarvisAI.dict"
            lines = path.read_text(encoding="utf-8").splitlines()
            self.assertIn("дж+арвис{,а,у,ом,е}", lines)
            self.assertIn("проверка г+олоса", lines)
            self.assertNotIn("г+олоса", lines)
            path.write_text("мой словарь", encoding="utf-8")
            ttsmod.install_rhvoice_dictionary(roamed)
            self.assertEqual(path.read_text(encoding="utf-8"), "мой словарь")

    def test_neural_voice_requires_runtime_and_keeps_pro_gate(self):
        from jarvisai.licensing.tiers import Tier
        from jarvisai.voice import neural

        with tempfile.TemporaryDirectory() as home:
            root = Path(home)
            voice = next(v for v in neural.NEURAL_VOICES if v.lang == "en")
            python = neural.piper_python(root)
            python.parent.mkdir(parents=True)
            python.touch()
            model = neural.model_path(root, voice)
            model.parent.mkdir()
            model.touch()
            self.assertEqual(neural.installed_voices(root), [])
            (root / f"piper-{neural.PIPER_VERSION}.ready").touch()
            model.with_suffix(".onnx.json").touch()
            self.assertEqual(neural.installed_voices(root), [voice])
            self.assertEqual(ttsmod.voice_tier(voice.token, voice.lang), Tier.PRO)
            self.assertFalse(Tier.FREE.includes(ttsmod.voice_tier(voice.token, voice.lang)))
            self.assertTrue(Tier.MAX.includes(ttsmod.voice_tier(voice.token, voice.lang)))

    def test_sapi_lists_max_voices_and_routes_to_max_synthesis(self):
        from unittest.mock import Mock, patch
        from jarvisai.licensing.tiers import Tier
        from jarvisai.voice.max_voice import MAX_VOICES

        com = Mock()
        client = Mock()
        win32 = types.ModuleType("win32com")
        win32.client = client
        client.Dispatch.return_value.GetVoices.return_value.Count = 0
        with tempfile.TemporaryDirectory() as home:
            root = Path(home)
            with patch.dict("sys.modules", {"pythoncom": com, "win32com": win32, "win32com.client": client}), \
                    patch.dict("os.environ", {"APPDATA": home, "JARVISAI_HOME": home}), \
                    patch.object(ttsmod, "installed_max_voices", return_value=tuple(MAX_VOICES)), \
                    patch.object(ttsmod, "MaxSynth") as synth:
                synth.return_value.root = root
                synth.return_value.speak.return_value = "completed"
                engine = ttsmod.Sapi5Engine()
                self.addCleanup(engine.close)
                voices = {v.id: v for v in engine.voices()}
                self.assertEqual(voices["qwen:ru"].lang, "ru")
                self.assertEqual(voices["qwen:en"].lang, "en")
                self.assertEqual(voices["qwen:butler-ru"].lang, "ru")
                self.assertEqual(voices["qwen:butler-en"].lang, "en")
                self.assertEqual(ttsmod.voice_tier("qwen:ru", "ru"), Tier.MAX)
                self.assertFalse(Tier.PRO.includes(ttsmod.voice_tier("qwen:en", "en")))
                engine.configure("qwen:butler-ru", 0, 75, "Headphones")
                self.assertEqual(engine.speak("Проверка."), "completed")
                synth.return_value.speak.assert_called_once_with("qwen:butler-ru", "Проверка.", 1, 0.75, "Headphones",
                                                                 engine._stop)

    def test_language_preferences_survive_restart(self):
        from jarvisai.settings.schema import AppSettings, SettingsStore
        with tempfile.TemporaryDirectory() as root:
            store = SettingsStore(Path(root) / "settings.json")
            settings = AppSettings()
            settings.voice.tts_voice = "legacy"
            settings.voice.tts_voice_en = "English"
            store.save(settings)
            restored = store.load()
            self.assertEqual(restored.voice.preferred_voice("ru"), "legacy")
            self.assertEqual(restored.voice.preferred_voice("en"), "English")
            restored.voice.tts_voice_ru = ""
            store.save(restored)
            self.assertIsNone(store.load().voice.preferred_voice("ru"))

    V = [ttsmod.VoiceInfo("ru1", "Microsoft Pavel", "ru"), ttsmod.VoiceInfo("ru2", "Microsoft Irina", "ru"),
         ttsmod.VoiceInfo("en1", "Microsoft Zira", "en"), ttsmod.VoiceInfo("de", "Hedda", "other")]

    def test_pick_auto_prefers_known(self):
        self.assertEqual(ttsmod.pick_voice(self.V, "ru", None)[0].id, "ru2")
        self.assertEqual(ttsmod.pick_voice(self.V, "en", None)[0].id, "en1")

    def test_manual_choice_applies_to_its_language_only(self):
        self.assertEqual(ttsmod.pick_voice(self.V, "ru", "ru1")[0].id, "ru1")
        self.assertEqual(ttsmod.pick_voice(self.V, "ru", "Microsoft Pavel")[0].id, "ru1")
        self.assertEqual(ttsmod.pick_voice(self.V, "en", "ru1")[0].id, "en1")       # ручной русский — для английского авто

    def test_missing_voices(self):
        self.assertEqual(ttsmod.pick_voice([], "ru", None), (None, "no_voices"))
        self.assertEqual(ttsmod.pick_voice([self.V[2]], "ru", None), (None, "no_voice_ru"))

    def test_rate_and_volume_mapping(self):
        self.assertEqual(ttsmod.rate_to_sapi(1.0), 0)
        self.assertEqual(ttsmod.rate_to_sapi(2.0), 10)
        self.assertEqual(ttsmod.rate_to_sapi(0.5), -10)
        self.assertEqual(ttsmod.rate_to_sapi(9), 10)
        self.assertEqual(ttsmod.volume_to_sapi(0.8), 80)
        self.assertEqual(ttsmod.volume_to_sapi(2), 100)

    def test_language_attr(self):
        self.assertEqual(ttsmod.lang_from_lcid(ttsmod.parse_language_attr("419")), "ru")
        self.assertEqual(ttsmod.lang_from_lcid(ttsmod.parse_language_attr("409;9")), "en")
        self.assertEqual(ttsmod.lang_from_lcid(ttsmod.parse_language_attr("809")), "en")
        self.assertEqual(ttsmod.lang_from_lcid(ttsmod.parse_language_attr("407")), "other")
        self.assertEqual(ttsmod.parse_language_attr("zz"), 0)

    def test_match_output(self):
        outs = ["Динамики (Realtek)", "Headphones (USB)"]
        self.assertEqual(ttsmod.match_output("Headphones (USB)", outs), outs[1])
        self.assertEqual(ttsmod.match_output("Headphones", outs), outs[1])
        self.assertIsNone(ttsmod.match_output("Other", outs))

    def _service(self, engine):
        ev = queue.Queue()
        svc = ttsmod.TtsService(lambda: engine, lambda i: ev.put(("start", i)),
                                lambda i, r, e: ev.put(("done", i, r, e)), lambda c, m: ev.put(("warn", c, m)))
        svc.start()
        self.assertTrue(svc.wait_ready(3))
        return svc, ev

    def test_service_speaks_with_settings(self):
        eng = FakeTtsEngine()
        svc, ev = self._service(eng)
        svc.speak(ttsmod.SpeakJob("1", "Готово", "ru", volume=0.4, rate=2.0, voice=None, output="Fake Speakers"))
        self.assertEqual(ev.get(timeout=2), ("start", "1"))
        self.assertEqual(ev.get(timeout=2), ("done", "1", "completed", None))
        self.assertEqual(eng.spoken[0]["voice"], "fake-ru")
        self.assertEqual((eng.spoken[0]["rate"], eng.spoken[0]["volume"]), (10, 40))
        self.assertEqual(eng.spoken[0]["output"], "Fake Speakers")
        svc.shutdown()

    def test_service_interrupt_and_queue_flush(self):
        eng = FakeTtsEngine(seconds=5.0)
        svc, ev = self._service(eng)
        svc.speak(ttsmod.SpeakJob("a", "Длинная фраза", "ru"))
        svc.speak(ttsmod.SpeakJob("b", "Вторая", "ru"))
        self.assertEqual(ev.get(timeout=2), ("start", "a"))
        t0 = time.monotonic()
        svc.stop()
        got = {ev.get(timeout=2)[:3] for _ in range(2)}
        self.assertLess(time.monotonic() - t0, 2.0)
        self.assertEqual(got, {("done", "a", "interrupted"), ("done", "b", "interrupted")})
        svc.shutdown()

    def test_service_no_voice_for_language(self):
        eng = FakeTtsEngine(voices=[ttsmod.VoiceInfo("en1", "Zira", "en")])
        svc, ev = self._service(eng)
        svc.speak(ttsmod.SpeakJob("1", "Готово", "ru"))
        self.assertEqual(ev.get(timeout=2), ("warn", "no_voice_ru", "ru"))
        self.assertEqual(ev.get(timeout=2), ("done", "1", "error", "no_voice_ru"))
        svc.shutdown()

    def test_service_engine_failure_is_survivable(self):
        svc, ev = self._service(FakeTtsEngine(fail=True))
        svc.speak(ttsmod.SpeakJob("1", "Готово", "ru"))
        kinds = [ev.get(timeout=2)[0] for _ in range(3)]
        self.assertEqual(kinds, ["start", "warn", "done"])
        svc.speak(ttsmod.SpeakJob("2", "Ещё", "ru"))
        self.assertEqual(ev.get(timeout=2)[0], "start")
        svc.shutdown()

    def test_interrupted_output_does_not_replay_on_fallback_voice(self):
        from jarvisai.licensing.tiers import Tier

        system = ttsmod.VoiceInfo("microsoft", "Microsoft Irina", "ru")
        premium = ttsmod.VoiceInfo(r"Tokens\RHVoice\Irina", "Irina", "ru")

        class Driver(FakeTtsEngine):
            def speak(self, text):
                super().speak(text)
                if self.voice_id == premium.id:
                    raise ttsmod.SpeechPlaybackError("stream failed after writing audio")
                return "completed"

        engine = Driver([system, premium], seconds=0)
        svc, ev = self._service(engine)
        self.addCleanup(svc.shutdown)
        svc.speak(ttsmod.SpeakJob("1", "Готово", "ru", voice=premium.id, tier=Tier.PRO))
        self.assertEqual(ev.get(timeout=2), ("start", "1"))
        self.assertEqual(ev.get(timeout=2)[0], "warn")
        self.assertEqual(ev.get(timeout=2), ("done", "1", "error", "tts_error"))
        self.assertEqual([item["voice"] for item in engine.spoken], [premium.id])

    def test_service_unavailable_engine(self):
        ev = queue.Queue()

        def boom():
            raise ImportError("No module named 'win32com'")

        svc = ttsmod.TtsService(boom, lambda i: None, lambda i, r, e: ev.put((i, r, e)), lambda c, m: ev.put(("warn", c)))
        svc.start()
        self.assertFalse(svc.wait_ready(3))
        self.assertIn("win32com", svc.error)
        svc.speak(ttsmod.SpeakJob("1", "Готово", "ru"))
        self.assertEqual(ev.get(timeout=2), ("warn", "tts_unavailable"))
        self.assertEqual(ev.get(timeout=2), ("1", "error", "tts_unavailable"))
        svc.shutdown()

    def test_zero_volume_is_silent(self):
        eng = FakeTtsEngine()
        svc, ev = self._service(eng)
        svc.speak(ttsmod.SpeakJob("1", "Готово", "ru", volume=0.0))
        self.assertEqual(ev.get(timeout=2), ("done", "1", "completed", None))
        self.assertEqual(eng.spoken, [])
        svc.shutdown()


class FakeUser32:
    """Заглушка user32: очередь сообщений потока, реестр горячих клавиш и «чужие» занятые комбинации."""

    def __init__(self, taken=()):
        self.q: queue.Queue = queue.Queue()
        self.registered: dict[int, tuple[int, int]] = {}
        self.taken = set(taken)
        self.tid = 4242
        self.queue_inited = False

    def current_thread_id(self): return self.tid
    def init_message_queue(self): self.queue_inited = True

    def register(self, hk_id, mods, vk):
        if (mods, vk) in self.taken:
            return False, hk.ERROR_HOTKEY_ALREADY_REGISTERED
        if vk == 0:
            return False, 87
        self.registered[hk_id] = (mods, vk)
        return True, 0

    def unregister(self, hk_id): self.registered.pop(hk_id, None)

    def get_message(self):
        m = self.q.get()
        return None if m is None else m

    def post_thread_message(self, tid, message, wparam=0):
        self.q.put(None if message == hk.WM_QUIT else (message, wparam))
        return True

    def press(self): self.q.put((hk.WM_HOTKEY, 1))


class HotkeyTests(unittest.TestCase):
    def test_parse_format_roundtrip(self):
        h = hk.parse_hotkey("ctrl + alt + j")
        self.assertEqual(hk.format_hotkey(h), "Ctrl+Alt+J")
        self.assertEqual(h, hk.Hotkey(hk.MOD_CONTROL | hk.MOD_ALT, ord("J")))
        self.assertEqual(hk.normalize_hotkey("shift+ctrl+f12"), "Ctrl+Shift+F12")
        self.assertEqual(hk.normalize_hotkey("F9"), "F9")
        self.assertEqual(hk.normalize_hotkey("win+space"), "Win+Space")

    def test_invalid(self):
        for bad in ("", "J", "Shift+A", "Ctrl+Alt", "Ctrl+Alt+Delete", "Ctrl+A+B", "Ctrl+Alt+Ж", "Ctrl+F25"):
            with self.assertRaises(hk.HotkeyError, msg=bad):
                hk.parse_hotkey(bad)

    def test_capture_helper(self):
        self.assertEqual(hk.hotkey_from_capture(True, True, False, False, ord("J")), "Ctrl+Alt+J")
        self.assertIsNone(hk.hotkey_from_capture(False, False, False, False, ord("J")))
        self.assertEqual(hk.hotkey_from_capture(False, False, False, False, 0x78), "F9")

    def test_default_is_valid(self):
        hk.parse_hotkey(hk.DEFAULT_HOTKEY)

    def _backend(self, **kw):
        api = FakeUser32(**kw)
        be = hk.Win32HotkeyBackend(api)
        return api, be

    def test_backend_registers_and_delivers_presses(self):
        api, be = self._backend()
        pressed = []
        mgr = hk.HotkeyManager(be, lambda: pressed.append(1), debounce=0.0)
        st = mgr.apply("Ctrl+Alt+J")
        self.assertTrue(st.ok)
        self.assertTrue(api.queue_inited)
        self.assertEqual(list(api.registered.values()), [(hk.MOD_CONTROL | hk.MOD_ALT, ord("J"))])
        api.press()
        api.press()
        for _ in range(100):
            if len(pressed) == 2:
                break
            time.sleep(0.01)
        self.assertEqual(len(pressed), 2)
        mgr.shutdown()
        self.assertEqual(api.registered, {})                    # при остановке клавиша снята

    def test_conflict_keeps_previous_hotkey(self):
        api, be = self._backend(taken={(hk.MOD_CONTROL | hk.MOD_ALT, ord("K"))})
        mgr = hk.HotkeyManager(be, lambda: None)
        self.assertTrue(mgr.apply("Ctrl+Alt+J").ok)
        st = mgr.apply("Ctrl+Alt+K")
        self.assertFalse(st.ok)
        self.assertEqual((st.code, st.text), ("conflict", "Ctrl+Alt+J"))
        self.assertEqual(len(api.registered), 1)
        self.assertEqual(mgr.active, "Ctrl+Alt+J")
        mgr.shutdown()

    def test_change_replaces_old(self):
        api, be = self._backend()
        mgr = hk.HotkeyManager(be, lambda: None)
        mgr.apply("Ctrl+Alt+J")
        self.assertTrue(mgr.apply("Ctrl+Shift+F5").ok)
        self.assertEqual(list(api.registered.values()), [(hk.MOD_CONTROL | hk.MOD_SHIFT, 0x74)])
        mgr.shutdown()

    def test_invalid_and_same_noop(self):
        api, be = self._backend()
        mgr = hk.HotkeyManager(be, lambda: None)
        self.assertEqual(mgr.apply("Q").code, "invalid")
        self.assertTrue(mgr.apply("Ctrl+Alt+J").ok)
        self.assertTrue(mgr.apply("ctrl+alt+j").ok)
        self.assertEqual(len(api.registered), 1)
        mgr.shutdown()

    def test_debounce(self):
        t = [0.0]
        be = hk.NullHotkeyBackend()
        n = []
        hk.HotkeyManager(be, lambda: n.append(1), clock=lambda: t[0], debounce=0.3)
        be.press(); t[0] = 0.1; be.press(); t[0] = 0.5; be.press()
        self.assertEqual(len(n), 2)

    def test_handler_exception_does_not_kill_loop(self):
        api, be = self._backend()
        calls = []

        def cb():
            calls.append(1)
            raise RuntimeError("boom")

        mgr = hk.HotkeyManager(be, cb, debounce=0.0)
        mgr.apply("Ctrl+Alt+J")
        api.press(); api.press()
        for _ in range(100):
            if len(calls) == 2:
                break
            time.sleep(0.01)
        self.assertEqual(len(calls), 2)
        mgr.shutdown()

    def test_register_before_start_fails_gracefully(self):
        be = hk.Win32HotkeyBackend(FakeUser32())
        self.assertFalse(be.register(hk.parse_hotkey("Ctrl+Alt+J")).ok)

    def test_null_backend_conflict(self):
        be = hk.NullHotkeyBackend()
        be.conflicts.add(hk.parse_hotkey("Ctrl+Alt+J"))
        self.assertEqual(hk.HotkeyManager(be, lambda: None).apply("Ctrl+Alt+J").code, "conflict")


if __name__ == "__main__":
    unittest.main()

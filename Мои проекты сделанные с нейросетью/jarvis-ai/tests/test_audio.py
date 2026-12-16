import logging
import random
import unittest

import numpy as np

from jarvisai.audio import synth
from jarvisai.audio.manager import BACKEND_RETRY_SECONDS, IDLE_CLOSE_SECONDS, SoundDeviceBackend, SoundManager
from jarvisai.audio.mixer import Mixer


def dominant_freq(x: np.ndarray) -> float:
    x = x.mean(axis=1) if x.ndim == 2 else x
    spec = np.abs(np.fft.rfft(x * np.hanning(len(x))))
    return float(np.argmax(spec) * synth.SAMPLE_RATE / len(x))


def all_variants():
    for name, builders in synth.SOUNDS.items():
        for i in range(len(builders)):
            yield name, i


class SynthTests(unittest.TestCase):
    def test_every_sound_variant_is_valid(self):
        for name, i in all_variants():
            x = synth.get(name, i)
            label = f"{name}#{i}"
            self.assertEqual(x.dtype, np.float32, label)
            self.assertEqual(x.ndim, 2, label)
            self.assertEqual(x.shape[1], 2, label)
            self.assertTrue(np.all(np.isfinite(x)), label)
            dur = len(x) / synth.SAMPLE_RATE
            max_duration = synth.TIMER_MELODY_SECONDS if name == "timer_done" else 1.8
            self.assertTrue(0.02 <= dur <= max_duration, f"{label}: {dur:.2f}s")
            self.assertLessEqual(float(np.max(np.abs(x))), 0.95, label)
            self.assertGreater(float(np.sqrt(np.mean(x ** 2))), 0.01, f"{label} тихий")
            self.assertLess(float(np.max(np.abs(x[0]))), 0.02, f"{label}: щелчок в начале")
            self.assertLess(float(np.max(np.abs(x[-1]))), 0.002, f"{label}: щелчок в конце")

    def test_deterministic(self):
        for name, builders in synth.SOUNDS.items():
            for i, build in enumerate(builders):
                np.testing.assert_array_equal(build(), build(), err_msg=f"{name}#{i}")

    def test_events_have_variety(self):
        """Разнообразие — цель: у частых событий не меньше трёх вариантов, и они РАЗНЫЕ."""
        for name in ("click", "toggle_on", "toggle_off", "success", "notify", "boot", "switch", "hover"):
            self.assertGreaterEqual(synth.variant_count(name), 3, name)
        for name, i in all_variants():
            if i == 0:
                continue
            a, b = synth.get(name, 0), synth.get(name, i)
            same = len(a) == len(b) and np.allclose(a, b)
            self.assertFalse(same, f"{name}: вариант {i} совпадает с нулевым")

    def test_total_number_of_distinct_sounds(self):
        self.assertGreaterEqual(sum(synth.variant_count(n) for n in synth.SOUNDS), 50)

    def test_required_events_exist(self):
        for name in ("click", "hover", "nav_home", "nav_chat", "nav_settings", "toggle_on", "toggle_off",
                     "volume_tick", "listen_start", "listen_stop", "success", "error", "denied", "notify",
                     "boot", "dialog_open", "dialog_close", "menu_collapse", "menu_expand",
                     "win_minimize", "win_maximize", "win_restore"):
            self.assertIn(name, synth.SOUNDS)

    def test_volume_ticks_get_brighter(self):
        freqs = [_centroid(synth.get("volume_tick", i).mean(axis=1))
                 for i in range(synth.variant_count("volume_tick"))]
        self.assertEqual(freqs, sorted(freqs))
        self.assertLess(freqs[0], freqs[-1] * 0.5)

    def test_variant_index_wraps(self):
        n = synth.variant_count("click")
        np.testing.assert_array_equal(synth.get("click", n), synth.get("click", 0))

    def test_tone_has_requested_frequency(self):
        t = synth.tone(1000.0, 0.5, decay=1.0)
        self.assertAlmostEqual(dominant_freq(t), 1000.0, delta=15.0)

    def test_fm_bell_keeps_its_pitch(self):
        self.assertAlmostEqual(dominant_freq(synth.fm_bell(1000.0, 0.5, 3.5, 0.5, decay=1.0)), 1000.0, delta=20.0)

    def test_chirp_rises_and_falls(self):
        up = synth.chirp(500, 2000, 0.4)
        half = len(up) // 2
        self.assertGreater(dominant_freq(up[half:]), dominant_freq(up[:half]) * 1.3)
        down = synth.chirp(2000, 500, 0.4)
        self.assertLess(dominant_freq(down[half:]), dominant_freq(down[:half]) * 0.8)

    def test_swoosh_direction(self):
        up, down = synth.swoosh(0.3, 300, 3000, 1), synth.swoosh(0.3, 3000, 300, 1)
        n = len(up) // 2
        self.assertGreater(_centroid(up[n:]), _centroid(up[:n]))
        self.assertLess(_centroid(down[n:]), _centroid(down[:n]))

    def test_band_noise_stays_in_band(self):
        x = synth.band_noise(0.5, 1000, 2000, 3)
        f = np.fft.rfftfreq(len(x), 1 / synth.SAMPLE_RATE)
        spec = np.abs(np.fft.rfft(x)) ** 2
        inside = spec[(f >= 700) & (f <= 2800)].sum()
        self.assertGreater(inside / spec.sum(), 0.85)

    def test_reverb_is_stereo_longer_and_decorrelated(self):
        dry = synth.tone(800, 0.1, decay=0.03)
        wet = synth.reverb(dry, tail=0.2)
        self.assertEqual(wet.shape, (len(dry) + int(0.2 * synth.SAMPLE_RATE), 2))
        self.assertFalse(np.allclose(wet[:, 0], wet[:, 1]))        # разные каналы — объём
        self.assertGreater(float(np.abs(wet[len(dry):]).max()), 0.0)   # есть хвост

    def test_listen_start_rises_and_stop_falls(self):
        s, e = synth.get("listen_start", 0), synth.get("listen_stop", 0)
        n = int(0.12 * synth.SAMPLE_RATE)
        self.assertGreater(dominant_freq(s[n:2 * n]), dominant_freq(s[:n]))
        self.assertLess(dominant_freq(e[n // 2:n]), dominant_freq(e[:n // 2]))

    def test_interface_click_is_short_and_broadband(self):
        click = synth.get("click", 0).mean(axis=1)
        spectrum = np.abs(np.fft.rfft(click * np.hanning(len(click)))) ** 2
        self.assertLess(len(click) / synth.SAMPLE_RATE, .10)
        self.assertLess(spectrum.max() / spectrum.sum(), .12)

    def test_place_and_echo_lengths(self):
        a = np.ones(100, dtype=np.float32)
        self.assertEqual(len(synth.place([(0.0, a), (0.001, a)])), int(0.001 * synth.SAMPLE_RATE) + 100)
        self.assertEqual(len(synth.echo(a, 0.001, 0.5, 2)), 100 + 2 * int(0.001 * synth.SAMPLE_RATE))

    def test_finalize_peak(self):
        x = synth.finalize(np.full(5000, 3.0, dtype=np.float32), 0.5)
        self.assertAlmostEqual(float(np.max(np.abs(x))), 0.5, places=5)

    def test_mono_fold_down_does_not_cancel(self):
        """Динамики ноутбука и часть Bluetooth играют сумму каналов: ноты не должны пропадать."""
        for name, i in all_variants():
            x = synth.get(name, i)
            mono = (x[:, 0] + x[:, 1]) / 2.0
            ratio = float((mono ** 2).sum() / (0.5 * ((x[:, 0] ** 2).sum() + (x[:, 1] ** 2).sum())))
            self.assertGreater(ratio, 0.3, f"{name}#{i}: {ratio:.2f}")

    def test_warm_up_fills_cache(self):
        synth.warm_up()
        for name, i in all_variants():
            self.assertIn((name, i), synth._cache)


def _centroid(x: np.ndarray) -> float:
    spec = np.abs(np.fft.rfft(x))
    f = np.fft.rfftfreq(len(x), 1 / synth.SAMPLE_RATE)
    return float((spec * f).sum() / spec.sum())


class MixerTests(unittest.TestCase):
    def test_empty_is_silence_with_stereo_shape(self):
        out = Mixer().render(64)
        self.assertEqual(out.shape, (64, 2))
        self.assertEqual(float(np.abs(out).max()), 0.0)

    def test_voices_sum_and_finish(self):
        m = Mixer()
        m.play(np.full(10, 0.2, dtype=np.float32))
        m.play(np.full(6, 0.3, dtype=np.float32))
        out = m.render(8)
        np.testing.assert_allclose(out[:6, 0], 0.5, atol=1e-6)
        np.testing.assert_allclose(out[6:8, 0], 0.2, atol=1e-6)
        np.testing.assert_allclose(out[:, 0], out[:, 1])
        self.assertTrue(m.active())
        m.render(8)
        self.assertFalse(m.active())

    def test_output_is_clipped(self):
        m = Mixer()
        for _ in range(4):
            m.play(np.full(10, 0.9, dtype=np.float32))
        self.assertLessEqual(float(m.render(10).max()), 1.0)

    def test_gain_and_voice_limit(self):
        m = Mixer(max_voices=2)
        for g in (1.0, 1.0, 0.5):
            m.play(np.ones(4, dtype=np.float32) * 0.1, gain=g)
        out = m.render(4)
        np.testing.assert_allclose(out[:, 0], 0.1 + 0.05, atol=1e-6)   # самый старый вытеснен

    def test_pan_moves_sound_between_channels_with_equal_power(self):
        for pan, (lo, hi) in ((-1.0, (1, 0)), (1.0, (0, 1))):
            m = Mixer()
            m.play(np.full(4, 0.2, dtype=np.float32), pan=pan)
            out = m.render(4)
            self.assertGreater(float(out[0, hi ^ 1] if hi else out[0, 0]), 0.0)
        m = Mixer(); m.play(np.full(4, 0.2, dtype=np.float32), pan=-1.0)
        left = m.render(4)
        self.assertGreater(float(left[0, 0]), 0.2)
        self.assertAlmostEqual(float(left[0, 1]), 0.0, places=6)
        m = Mixer(); m.play(np.full(4, 0.2, dtype=np.float32), pan=0.0)
        c = m.render(4)
        power_c = float(c[0, 0] ** 2 + c[0, 1] ** 2)
        m = Mixer(); m.play(np.full(4, 0.2, dtype=np.float32), pan=0.5)
        r = m.render(4)
        self.assertAlmostEqual(float(r[0, 0] ** 2 + r[0, 1] ** 2), power_c, places=5)
        self.assertGreater(float(r[0, 1]), float(r[0, 0]))

    def test_stereo_voice_keeps_its_channels(self):
        m = Mixer()
        x = np.stack([np.full(4, 0.1, dtype=np.float32), np.full(4, 0.3, dtype=np.float32)], axis=1)
        m.play(x)
        out = m.render(4)
        np.testing.assert_allclose(out[:, 0], 0.1, atol=1e-6)
        np.testing.assert_allclose(out[:, 1], 0.3, atol=1e-6)

    def test_master_volume_scales_output_and_is_smooth(self):
        m = Mixer()
        m.play(np.full(3000, 0.5, dtype=np.float32))
        m.set_master(0.0)
        first = m.render(1000)
        self.assertEqual(float(first[-1, 0]), 0.0)                       # к концу блока — тишина
        self.assertGreater(float(first[0, 0]), 0.45)                     # но не обрыв с первого отсчёта
        self.assertTrue(np.all(np.diff(first[:, 0]) <= 1e-6))            # монотонный спад, без ступенек
        np.testing.assert_allclose(m.render(1000), 0.0, atol=1e-7)       # дальше — тишина

    def test_master_applies_to_voices_already_playing(self):
        m = Mixer()
        m.play(np.full(5000, 0.8, dtype=np.float32))
        np.testing.assert_allclose(m.render(100)[:, 0], 0.8, atol=1e-6)
        m.set_master(0.5)
        m.render(100)                                                    # блок перехода
        np.testing.assert_allclose(m.render(100)[:, 0], 0.4, atol=1e-6)

    def test_master_immediate_has_no_ramp(self):
        m = Mixer()
        m.set_master(0.5, immediate=True)
        m.play(np.full(10, 0.8, dtype=np.float32))
        np.testing.assert_allclose(m.render(10)[:, 0], 0.4, atol=1e-6)

    def test_replacing_a_playing_group_fades_without_cutting_other_groups(self):
        mixer = Mixer()
        clip = np.full(2000, 0.2, dtype=np.float32)
        mixer.play(clip, group="interface")
        mixer.play(clip, group="timer")
        mixer.render(64)
        mixer.play(np.zeros_like(clip), group="interface")
        out = mixer.render(500)
        self.assertAlmostEqual(float(out[0, 0]), 0.4, places=5)
        self.assertAlmostEqual(float(out[-1, 0]), 0.2, places=5)
        self.assertTrue(np.all(np.diff(out[:, 0]) <= 1e-6))


class FakeBackend:
    def __init__(self, fail=False):
        self.starts, self.stops, self.fail = 0, 0, fail

    def start(self, render):
        if self.fail:
            raise OSError("no device")
        self.starts += 1

    def stop(self):
        self.stops += 1


class ManagerTests(unittest.TestCase):
    def make(self, **kw):
        self.t = [0.0]
        self.backend = FakeBackend(kw.pop("fail", False))
        return SoundManager(self.backend, clock=lambda: self.t[0], **kw)

    def test_plays_and_starts_backend(self):
        m = self.make()
        self.assertTrue(m.play("click"))
        self.assertEqual(self.backend.starts, 1)

    def test_disabled_or_zero_volume_is_silent(self):
        self.assertFalse(self.make(enabled=False).play("click"))
        self.assertFalse(self.make(volume=0.0).play("click"))
        self.assertEqual(self.backend.starts, 0)

    def test_hover_only_when_enabled_in_settings(self):
        self.assertFalse(self.make(hover=False).play("hover"))
        self.assertTrue(self.make(hover=True).play("hover"))

    def test_unknown_sound_ignored(self):
        self.assertFalse(self.make().play("nope"))

    def test_rate_limit_per_sound(self):
        m = self.make()
        self.assertTrue(m.play("click"))
        self.t[0] = 0.01
        self.assertFalse(m.play("click"))
        self.assertTrue(m.play("notify"))      # другой звук — можно
        self.t[0] = 0.5
        self.assertTrue(m.play("click"))

    def test_backend_can_recover_after_a_temporary_failure(self):
        logging.disable(logging.CRITICAL)
        self.addCleanup(logging.disable, logging.NOTSET)
        m = self.make(fail=True)
        self.assertFalse(m.play("click"))
        self.backend.fail = False
        self.assertFalse(m.play("notify"))  # wait briefly before trying again
        self.t[0] = BACKEND_RETRY_SECONDS + 0.1
        self.assertTrue(m.play("notify"))

    def test_same_device_selection_preserves_idle_tracking(self):
        backend = SoundDeviceBackend()
        from unittest.mock import Mock
        stream = Mock(active=True)
        backend._stream = stream
        time = [0.0]
        manager = SoundManager(backend, clock=lambda: time[0])
        self.assertTrue(manager.play("click"))
        manager.set_output_device(None)
        manager._mixer.render(synth.SAMPLE_RATE)
        manager.idle_check()
        time[0] = IDLE_CLOSE_SECONDS + 0.1
        manager.idle_check()
        stream.close.assert_called_once()

    def test_preview_replaces_previous_preview_and_can_be_stopped(self):
        m = self.make()
        self.assertTrue(m.play("timer_done", variant=0, preview=True))
        self.assertTrue(m.play("click", variant=1, preview=True))
        out = m._mixer.render(synth.SAMPLE_RATE)
        click = synth.get("click", 1)
        np.testing.assert_allclose(out[:len(click)], click * m.gain, atol=1e-6)
        self.assertFalse(out[len(click):].any())
        m.play("timer_done", variant=0, preview=True)
        m._mixer.render(600)
        m.stop_preview()
        stopped = m._mixer.render(600)
        self.assertFalse(stopped[400:].any())

    def test_interface_volume_updates_a_sound_already_playing(self):
        reference = self.make(volume=1.0)
        reference.play("timer_done", variant=0)
        reference._mixer.render(700)
        reference._mixer.render(400)
        unadjusted = reference._mixer.render(300)
        manager = self.make(volume=1.0)
        manager.play("timer_done", variant=0)
        manager._mixer.render(700)
        manager.configure(True, 0.5, False)
        manager._mixer.render(400)
        np.testing.assert_allclose(manager._mixer.render(300), unadjusted * manager.gain, atol=1e-6)

    def test_stream_closes_after_silence(self):
        m = self.make()
        m.play("click")
        self.t[0] = 5.0
        m._mixer.render(100000)                # воспроизведение закончилось
        m.idle_check()                         # засекли начало тишины
        self.assertEqual(self.backend.stops, 0)
        self.t[0] = 5.0 + IDLE_CLOSE_SECONDS + 0.1
        m.idle_check()
        self.assertEqual(self.backend.stops, 1)

    def test_volume_curve_monotonic_and_bounded(self):
        m = self.make()
        gains = []
        for v in (0.0, 0.25, 0.5, 0.75, 1.0):
            m.configure(True, v, False)
            gains.append(m.gain)
        self.assertEqual(gains, sorted(gains))
        self.assertEqual(gains[0], 0.0)
        self.assertAlmostEqual(gains[-1], 1.0)

    # ---- общая громкость
    def test_master_volume_zero_is_silent_and_does_not_open_device(self):
        m = self.make(master=0.0)
        self.assertFalse(m.play("click"))
        self.assertEqual(self.backend.starts, 0)

    def test_master_volume_is_monotonic_and_bounded(self):
        m = self.make()
        gains = []
        for v in (0.0, 0.25, 0.5, 0.75, 1.0):
            m.set_master(v)
            gains.append(m.master_gain)
        self.assertEqual(gains, sorted(gains))
        self.assertEqual(gains[0], 0.0)
        self.assertAlmostEqual(gains[-1], 1.0)
        m.set_master(7.0)
        self.assertEqual(m.master, 1.0)
        m.set_master(-1.0)
        self.assertEqual(m.master, 0.0)

    def test_master_volume_changes_loudness_of_what_is_playing(self):
        m = self.make(master=1.0)
        m.play("notify", variant=0)
        loud = float(np.abs(m._mixer.render(2000)).max())
        m = self.make(master=1.0)
        m.play("notify", variant=0)
        m.set_master(0.3)
        m._mixer.render(2000)                                   # блок плавного перехода
        quiet = float(np.abs(m._mixer.render(2000)).max())
        self.assertLess(quiet, loud * 0.5)

    def test_master_and_interface_volume_multiply(self):
        a, b = self.make(volume=1.0, master=1.0), self.make(volume=0.5, master=0.5)
        a.play("notify", variant=0, pan=0.0)
        b.play("notify", variant=0, pan=0.0)
        pa = float(np.abs(a._mixer.render(2000)).max())
        pb = float(np.abs(b._mixer.render(2000)).max())
        self.assertAlmostEqual(pb / pa, (0.5 ** 1.6) * (0.5 ** 1.6), delta=0.02)

    # ---- варианты и панорама
    def test_variants_do_not_repeat_back_to_back(self):
        m = self.make(rng=random.Random(5))
        seen = []
        for _ in range(60):
            self.t[0] += 1.0
            m.play("click")
            seen.append(m._last_variant["click"])
        self.assertTrue(all(a != b for a, b in zip(seen, seen[1:])))
        self.assertEqual(set(seen), set(range(synth.variant_count("click"))))

    def test_explicit_variant_is_honoured(self):
        m = self.make()
        m.play("volume_tick", variant=5)
        self.assertEqual(m._last_variant["volume_tick"], 5)

    def test_pan_reaches_the_mixer(self):
        m = self.make()
        m.play("notify", variant=0, pan=-1.0)
        out = m._mixer.render(2000)
        self.assertGreater(float(np.abs(out[:, 0]).max()), 0.05)
        self.assertEqual(float(np.abs(out[:, 1]).max()), 0.0)

    def test_every_event_plays_through_the_manager(self):
        for name in synth.SOUNDS:
            m = self.make(hover=True)
            self.assertTrue(m.play(name), name)

    def test_configure_off_clears_playing_sounds(self):
        m = self.make()
        m.play("boot")
        m.configure(False, 0.5, False)
        self.assertFalse(m._mixer.active())


if __name__ == "__main__":
    unittest.main()

import math
import unittest

import numpy as np

from jarvisai.core.types import AssistantState
from jarvisai.settings.schema import AppSettings
from jarvisai.ui.animations.engine import AnimationConfig, AnimationEngine, MAX_DT
from jarvisai.ui.animations.fields import ParticleField, RainField
from jarvisai.ui.animations.geometry import (circle_points, depth_to_alpha, fibonacci_sphere,
                                              latitude_circle, nearest_edges, project,
                                              rotation_matrix)
from jarvisai.ui.animations.governor import FpsMeter, QualityGovernor
from jarvisai.ui.animations.policy import (HOVER_FPS, IDLE_FPS, INACTIVE_FPS, INTERACTION_HOLD,
                                            NORMAL_FPS_CAP, OTHER_PAGE_FPS, plan_frames)
from jarvisai.ui.animations.smoothing import AttackRelease, Smoothed, smooth_factor
from jarvisai.ui.animations.sphere_model import SphereModel


class SmoothingTests(unittest.TestCase):
    def test_frame_rate_independent(self):
        a, b = Smoothed(0.0, 0.3), Smoothed(0.0, 0.3)
        for _ in range(30):
            a.update(1.0, 1 / 30)
        for _ in range(120):
            b.update(1.0, 1 / 120)
        self.assertAlmostEqual(a.value, b.value, places=6)

    def test_monotonic_no_overshoot(self):
        s, prev = Smoothed(0.0, 0.2), 0.0
        for _ in range(200):
            v = s.update(1.0, 1 / 60)
            self.assertGreaterEqual(v, prev)
            self.assertLessEqual(v, 1.0)
            prev = v

    def test_zero_tau_snaps(self):
        self.assertEqual(smooth_factor(0.016, 0.0), 1.0)

    def test_attack_faster_than_release(self):
        ar = AttackRelease()
        up = ar.update(1.0, 0.05)
        ar.value = 1.0
        down = 1.0 - ar.update(0.0, 0.05)
        self.assertGreater(up, down)


class GeometryTests(unittest.TestCase):
    def test_points_on_unit_sphere_and_count(self):
        p = fibonacci_sphere(500)
        self.assertEqual(p.shape, (500, 3))
        np.testing.assert_allclose(np.linalg.norm(p, axis=1), 1.0, atol=1e-9)
        self.assertEqual(fibonacci_sphere(0).shape, (0, 3))

    def test_rotation_preserves_radius_and_is_orthonormal(self):
        r = rotation_matrix(1.234, 0.35)
        np.testing.assert_allclose(r @ r.T, np.eye(3), atol=1e-12)
        p = fibonacci_sphere(100) @ r.T
        np.testing.assert_allclose(np.linalg.norm(p, axis=1), 1.0, atol=1e-9)

    def test_projection_bounds_and_depth(self):
        xy, depth = project(fibonacci_sphere(400), rotation_matrix(0.5, 0.3), 100, 200, 50)
        self.assertTrue(np.all(np.abs(xy[:, 0] - 100) <= 50 + 1e-9))
        self.assertTrue(np.all(np.abs(xy[:, 1] - 200) <= 50 + 1e-9))
        self.assertTrue(np.all(np.abs(depth) <= 1 + 1e-9))

    def test_circle_is_perpendicular_to_axis_and_unit(self):
        axis = np.array([0.3, 0.8, 0.5])
        pts = circle_points(axis, 64, phase=0.7)
        np.testing.assert_allclose(np.linalg.norm(pts, axis=1), 1.0, atol=1e-9)
        np.testing.assert_allclose(pts @ (axis / np.linalg.norm(axis)), 0.0, atol=1e-9)
        np.testing.assert_allclose(circle_points(np.array([0, 0, 1.0]), 8)[:, 2], 0.0, atol=1e-9)

    def test_poles_are_on_y_axis_so_yaw_spins_like_a_globe(self):
        p = fibonacci_sphere(400)
        self.assertGreater(p[:, 1].max(), 0.99)
        self.assertLess(p[:, 1].min(), -0.99)
        r = rotation_matrix(1.0, 0.0)               # вращение вокруг Y не меняет высоту точек
        np.testing.assert_allclose((p @ r.T)[:, 1], p[:, 1], atol=1e-12)

    def test_latitude_circle(self):
        c = latitude_circle(np.radians(30), 50)
        np.testing.assert_allclose(np.linalg.norm(c, axis=1), 1.0, atol=1e-9)
        np.testing.assert_allclose(c[:, 1], np.sin(np.radians(30)), atol=1e-12)

    def test_nearest_edges_are_unique_local_and_valid(self):
        pts = fibonacci_sphere(120)
        e = nearest_edges(pts, 3)
        self.assertEqual(e.shape[1], 2)
        self.assertTrue(np.all(e[:, 0] < e[:, 1]))
        self.assertEqual(len(e), len({tuple(x) for x in e.tolist()}))
        self.assertTrue(np.all((e >= 0) & (e < 120)))
        ang = np.arccos(np.clip(np.sum(pts[e[:, 0]] * pts[e[:, 1]], axis=1), -1, 1))
        self.assertLess(ang.max(), 0.6)             # рёбра только между соседями, не через сферу
        self.assertTrue(set(e.ravel().tolist()) == set(range(120)))   # нет «висящих» узлов
        self.assertEqual(len(nearest_edges(pts[:1], 3)), 0)

    def test_far_side_is_dimmer(self):
        a = depth_to_alpha(np.array([-1.0, 0.0, 1.0]))
        self.assertLess(a[0], a[1])
        self.assertLess(a[1], a[2])


class FieldTests(unittest.TestCase):
    def test_particles_stay_in_unit_square_and_move(self):
        f = ParticleField(50, seed=3)
        before = f.pos.copy()
        for _ in range(500):
            f.step(0.05, 1.0)
        self.assertTrue(np.all((f.pos >= 0) & (f.pos < 1)))
        self.assertFalse(np.allclose(before, f.pos))
        xy, alpha, size, depth = f.snapshot(10)
        self.assertEqual((len(xy), len(alpha), len(size), len(depth)), (10, 10, 10, 10))
        self.assertTrue(np.all((depth > 0) & (depth <= 1)))
        self.assertTrue(np.all((alpha > 0) & (alpha <= 1)))
        self.assertEqual(len(f.snapshot(999)[0]), 50)
        self.assertEqual(len(f.snapshot(-5)[0]), 0)

    def test_rain_recycles_columns(self):
        r = RainField(20, seed=1)
        for _ in range(2000):
            r.step(0.05, 1.0)
            x, head, length, alpha, depth = r.streaks(20)
            self.assertTrue(np.all(head - length <= 1.0 + 0.2))
        self.assertTrue(np.all((x >= 0) & (x <= 1)))


class SphereModelTests(unittest.TestCase):
    def run_state(self, state, seconds=4.0, level=0.0):
        m = SphereModel()
        m.set_state(state)
        p = None
        for _ in range(int(seconds * 60)):
            p = m.step(1 / 60, level)
        return p

    def test_listening_glows_more_than_idle(self):
        self.assertGreater(self.run_state(AssistantState.LISTENING).glow,
                           self.run_state(AssistantState.IDLE).glow)

    def test_only_error_mixes_alarm_tint(self):
        self.assertAlmostEqual(self.run_state(AssistantState.IDLE).error_mix, 0.0, places=2)
        self.assertGreater(self.run_state(AssistantState.ERROR).error_mix, 0.9)

    def mean_pulse(self, state, level):
        m = SphereModel()
        m.set_state(state)
        for _ in range(240):                      # выходим на установившийся режим
            m.step(1 / 60, level)
        vals = [m.step(1 / 60, level).pulse for _ in range(240)]  # 4 с — несколько периодов
        return sum(vals) / len(vals)

    def test_level_drives_pulse_when_listening_not_when_idle(self):
        self.assertGreater(self.mean_pulse(AssistantState.LISTENING, 1.0), 0.08)
        self.assertLess(abs(self.mean_pulse(AssistantState.IDLE, 1.0)), 0.01)
        self.assertLess(abs(self.mean_pulse(AssistantState.LISTENING, 0.0)), 0.01)

    def test_rotation_faster_when_thinking(self):
        def turns(state):
            m = SphereModel(); m.set_state(state)
            for _ in range(240):
                m.step(1 / 60)
            total = 0.0
            last = m.step(0.0).yaw
            for _ in range(60):
                y = m.step(1 / 60).yaw
                total += (y - last) % (2 * math.pi)
                last = y
            return total
        self.assertGreater(turns(AssistantState.THINKING), turns(AssistantState.IDLE) * 3)

    def test_state_effects_fade_in_for_their_state_only(self):
        for state, attr in ((AssistantState.LISTENING, "fx_listen"), (AssistantState.THINKING, "fx_think"),
                            (AssistantState.ACTING, "fx_act"), (AssistantState.SPEAKING, "fx_speak")):
            p = self.run_state(state, 3.0)
            self.assertGreater(getattr(p, attr), 0.9, attr)
            others = [getattr(p, a) for a in ("fx_listen", "fx_think", "fx_act", "fx_speak") if a != attr]
            self.assertLess(max(others), 0.05)
        idle = self.run_state(AssistantState.IDLE, 3.0)
        self.assertLess(idle.fx_listen + idle.fx_think + idle.fx_act + idle.fx_speak, 0.05)

    def test_effects_fade_smoothly_not_instantly(self):
        m = SphereModel(); m.set_state(AssistantState.LISTENING)
        for _ in range(240):
            m.step(1 / 60)
        m.set_state(AssistantState.IDLE)
        first = m.step(1 / 60).fx_listen
        self.assertGreater(first, 0.9)              # за один кадр не пропал

    def test_ripples_bounded_aged_and_only_when_listening_or_speaking(self):
        m = SphereModel(); m.set_state(AssistantState.LISTENING)
        seen = 0
        for _ in range(600):
            p = m.step(1 / 60, 0.9)
            self.assertLessEqual(len(p.ripples), 4)
            self.assertTrue(all(0.0 <= a < 1.0 for a in p.ripples))
            seen = max(seen, len(p.ripples))
        self.assertGreaterEqual(seen, 2)
        idle = SphereModel()
        for _ in range(600):
            self.assertEqual(idle.step(1 / 60, 0.9).ripples, ())

    def test_scan_moves_only_while_busy(self):
        busy = SphereModel(); busy.set_state(AssistantState.ACTING)
        idle = SphereModel()
        sb = [busy.step(1 / 60).scan for _ in range(120)]
        si = [idle.step(1 / 60).scan for _ in range(120)]
        self.assertGreater(len(set(round(x, 3) for x in sb)), 20)
        self.assertEqual(set(si), {0.0})
        self.assertTrue(all(0.0 <= x < 1.0 for x in sb))

    def test_glow_in_range(self):
        for st in AssistantState:
            p = self.run_state(st, 2.0, 1.0)
            self.assertTrue(0.0 <= p.glow <= 1.0)


class GovernorTests(unittest.TestCase):
    def test_overload_lowers_quality_and_recovers(self):
        g = QualityGovernor()
        for _ in range(300):
            g.update(60.0, 30, 1 / 30)   # 60 мс при бюджете ~26 мс
        low = g.quality
        self.assertLess(low, 0.6)
        self.assertGreaterEqual(low, 0.3)
        for _ in range(3000):
            g.update(2.0, 30, 1 / 30)
        self.assertGreater(g.quality, low)

    def test_high_fps_limit_does_not_starve_effects(self):
        """Лимит 120 FPS не должен делать бюджет кадра недостижимым и срезать эффекты."""
        g = QualityGovernor()
        for _ in range(2000):
            g.update(10.0, 120, 1 / 60)         # 10 мс на кадр — нормально для 60 FPS
        self.assertEqual(g.quality, 1.0)

    def test_light_load_keeps_full_quality(self):
        g = QualityGovernor()
        for _ in range(300):
            g.update(5.0, 30, 1 / 30)
        self.assertEqual(g.quality, 1.0)

    def test_fps_meter(self):
        m = FpsMeter()
        self.assertIsNone(m.fps)
        for _ in range(200):
            m.tick(1 / 30)
        self.assertAlmostEqual(m.fps, 30.0, places=3)


class EngineTests(unittest.TestCase):
    def test_winter_snow_falls_respects_snow_setting_and_replaces_rain(self):
        settings = AppSettings()
        config = AnimationConfig.from_settings(settings)
        self.assertTrue(config.winter)
        self.assertEqual(config.rain_columns, 0)
        self.assertGreaterEqual(config.particle_count, 100)
        engine = AnimationEngine(config, seed=3)
        first = engine.state.particles[0].copy()
        frame = engine.step(0.05)
        self.assertTrue(np.all(((frame.particles[0][:, 1] - first[:, 1]) % 1.0) > 0))
        settings.appearance.winter_snow_density = 200
        engine.set_config(AnimationConfig.from_settings(settings))
        self.assertEqual(len(engine.step(0.0).particles[0]), 2 * config.particle_count)
        settings.appearance.winter_snow_density = 25
        engine.set_config(AnimationConfig.from_settings(settings))
        self.assertEqual(len(engine.step(0.0).particles[0]), config.particle_count // 4)
        settings.appearance.winter_snow = False
        self.assertEqual(AnimationConfig.from_settings(settings).particle_count, 0)
        settings.appearance.winter_snow = True
        settings.performance.animation_intensity = 0
        frozen = AnimationConfig.from_settings(settings)
        self.assertFalse(frozen.animated)
        self.assertEqual(frozen.particle_count, 0)

    def make(self, **overrides):
        s = AppSettings()
        for k, v in overrides.items():
            sect, name = k.split("__")
            setattr(getattr(s, sect), name, v)
        return AnimationEngine(AnimationConfig.from_settings(s), seed=7)

    def test_focus_follows_cursor_smoothly_without_jumps(self):
        e = self.make()
        start = e.state.focus
        prev, biggest = start, 0.0
        for _ in range(120):
            st = e.step(1 / 60, cursor=(0.9, 0.1))
            biggest = max(biggest, abs(st.focus[0] - prev[0]), abs(st.focus[1] - prev[1]))
            prev = st.focus
        self.assertLess(biggest, 0.02)                 # ни одного резкого скачка за кадр
        self.assertAlmostEqual(prev[0], 0.9, delta=0.03)
        self.assertAlmostEqual(prev[1], 0.1, delta=0.03)

    def test_focus_returns_when_cursor_leaves(self):
        e = self.make()
        for _ in range(180):
            e.step(1 / 60, cursor=(1.0, 1.0))
        for _ in range(400):
            st = e.step(1 / 60, cursor=None)
        self.assertAlmostEqual(st.focus[0], 0.5, delta=0.02)

    def test_cursor_outside_is_clamped(self):
        e = self.make()
        for _ in range(300):
            st = e.step(1 / 60, cursor=(5.0, -3.0))
        self.assertLessEqual(st.focus[0], 1.0)
        self.assertGreaterEqual(st.focus[1], 0.0)

    def test_long_pause_does_not_teleport(self):
        e = self.make()
        before = e.state.sphere.yaw
        e.step(60.0, cursor=(1.0, 1.0))               # приложение «спало» минуту
        self.assertLess(abs(e.state.focus[0] - 0.5), 0.2)
        self.assertLessEqual((e.state.sphere.yaw - before) % (2 * math.pi), 0.5)

    def test_toggles_remove_effects(self):
        e = self.make(appearance__winter_theme=False, appearance__digital_rain=False, appearance__particles=False)
        st = e.step(1 / 30)
        self.assertEqual(len(st.rain[0]), 0)
        self.assertEqual(len(st.particles[0]), 0)

    def test_eco_mode_is_cheaper(self):
        s = AppSettings()
        s.appearance.winter_theme = False
        full = AnimationConfig.from_settings(s)
        s.performance.eco_mode = True
        eco = AnimationConfig.from_settings(s)
        self.assertLessEqual(eco.fps, 20)
        self.assertLess(eco.particle_count, full.particle_count)
        self.assertLess(eco.rain_columns, full.rain_columns)
        self.assertLess(eco.sphere_points, full.sphere_points)

    def test_adaptive_flag_comes_from_settings(self):
        s = AppSettings()
        self.assertTrue(AnimationConfig.from_settings(s).adaptive)
        s.performance.adaptive_fps = False
        self.assertFalse(AnimationConfig.from_settings(s).adaptive)

    def test_field_dt_moves_fields_only_when_given(self):
        e = self.make()
        before = e._rain.head.copy()
        e.step(1 / 120, field_dt=0.0)                       # кадр «только сфера»: дождь стоит
        np.testing.assert_array_equal(before, e._rain.head)
        e.step(1 / 120, field_dt=3 / 120)                   # тик фона: сдвиг на накопленное время
        self.assertFalse(np.array_equal(before, e._rain.head))

    def test_standard_background_is_rich_enough(self):
        s = AppSettings()
        s.appearance.winter_theme = False
        cfg = AnimationConfig.from_settings(s)
        self.assertGreaterEqual(cfg.particle_count, 100)
        self.assertGreaterEqual(cfg.rain_columns, 60)
        self.assertTrue(cfg.nebula)
        s.performance.eco_mode = True
        self.assertFalse(AnimationConfig.from_settings(s).nebula)

    def test_high_fps_limit_keeps_full_effects(self):
        s = AppSettings(); s.performance.fps_limit = 120
        s.appearance.winter_theme = False
        e = AnimationEngine(AnimationConfig.from_settings(s), seed=1)
        for _ in range(900):
            st = e.step(1 / 60, frame_cost_ms=9.0)
        self.assertEqual(st.quality, 1.0)
        self.assertEqual(len(st.rain[0]), AnimationConfig.from_settings(s).rain_columns)

    def test_sim_time_advances(self):
        e = self.make()
        t0 = e.state.t
        e.step(1 / 30)
        self.assertGreater(e.state.t, t0)

    def test_zero_intensity_disables_animation(self):
        s = AppSettings(); s.performance.animation_intensity = 0.0
        cfg = AnimationConfig.from_settings(s)
        self.assertFalse(cfg.animated)
        self.assertEqual((cfg.particle_count, cfg.rain_columns), (0, 0))
        self.assertIsNone(AnimationEngine(cfg, 1).step(1 / 30).fps)

    def test_fps_limit_respected(self):
        s = AppSettings(); s.performance.fps_limit = 60
        self.assertEqual(AnimationConfig.from_settings(s).fps, 60)

    def test_overloaded_frames_reduce_visible_effects(self):
        for winter, field in ((False, "rain"), (True, "particles")):
            with self.subTest(winter=winter):
                e = self.make(appearance__winter_theme=winter)
                full = len(getattr(e.step(1 / 30, frame_cost_ms=1.0), field)[0])
                for _ in range(600):
                    st = e.step(1 / 30, frame_cost_ms=80.0)
                self.assertLess(len(getattr(st, field)[0]), full)
                self.assertLess(st.quality, 1.0)

    def test_state_change_reaches_sphere(self):
        e = self.make()
        e.set_state(AssistantState.LISTENING)
        for _ in range(240):
            st = e.step(1 / 60)
        self.assertEqual(e.assistant_state, AssistantState.LISTENING)
        self.assertGreater(st.sphere.glow, 0.6)

    def test_max_dt_constant_sane(self):
        self.assertLessEqual(MAX_DT, 0.25)


class FramePolicyTests(unittest.TestCase):
    IDLE = AssistantState.IDLE

    def plan(self, **kw):
        args = dict(limit=120, adaptive=True, state=self.IDLE, on_home=True, app_active=True,
                    since_interaction=0.0)
        args.update(kw)
        return plan_frames(**args)

    def test_mouse_movement_in_idle_state_is_capped_below_full_limit(self):
        # лишние кадры стоят видеокарты (композиция окна в DWM): мышь — не повод рисовать 120 в секунду
        self.assertEqual(self.plan(since_interaction=0.2).fps, HOVER_FPS)
        self.assertEqual(self.plan(limit=30, since_interaction=0.2).fps, 30)       # лимит ниже — он и действует

    def test_idle_drops_fps_after_hold(self):
        self.assertEqual(self.plan(since_interaction=INTERACTION_HOLD + 0.1).fps, IDLE_FPS)

    def test_tiers_are_ordered(self):
        self.assertLess(INACTIVE_FPS, IDLE_FPS)
        self.assertLess(IDLE_FPS, HOVER_FPS)
        self.assertLessEqual(HOVER_FPS, NORMAL_FPS_CAP)

    def test_active_states_keep_full_limit_even_without_mouse(self):
        for st in (AssistantState.LISTENING, AssistantState.THINKING, AssistantState.ACTING,
                   AssistantState.SPEAKING, AssistantState.ERROR):
            self.assertEqual(self.plan(state=st, since_interaction=99.0).fps, 120, st)

    def test_adaptive_off_never_drops_when_active_app(self):
        self.assertEqual(self.plan(adaptive=False, since_interaction=99.0).fps, 120)
        self.assertEqual(self.plan(adaptive=False, since_interaction=0.0).fps, 120)

    def test_limit_is_a_ceiling(self):
        self.assertEqual(self.plan(limit=30, since_interaction=0.0).fps, 30)
        self.assertEqual(self.plan(limit=10, since_interaction=99.0).fps, 10)
        self.assertEqual(self.plan(limit=60, state=AssistantState.LISTENING).fps, 60)

    def test_other_app_in_front_is_throttled_but_own_dialog_is_not(self):
        self.assertEqual(self.plan(app_active=False).fps, INACTIVE_FPS)
        self.assertEqual(self.plan(app_active=True).fps, HOVER_FPS)    # диалог «Улучшить» — наше окно

    def test_other_pages_are_capped(self):
        self.assertEqual(self.plan(on_home=False).fps, OTHER_PAGE_FPS)

    def test_background_ticks_less_often_than_sphere(self):
        self.assertEqual(self.plan(state=AssistantState.LISTENING, limit=120).bg_every, 4)   # 30 Гц фона
        self.assertEqual(self.plan(state=AssistantState.LISTENING, limit=60).bg_every, 2)
        self.assertEqual(self.plan(limit=30).bg_every, 1)
        self.assertEqual(self.plan(limit=120, since_interaction=99.0).bg_every, 1)           # простой
        self.assertEqual(self.plan(on_home=False).bg_every, 1)

    def test_idle_costs_far_fewer_frames_than_before(self):
        """Главный экран в простое: не больше 20 композиций окна в секунду."""
        self.assertLessEqual(self.plan(since_interaction=99.0).fps, 20)

    def test_plan_is_always_valid(self):
        for lim in (1, 10, 30, 60, 120):
            for ad in (True, False):
                for st in AssistantState:
                    for home in (True, False):
                        for act in (True, False):
                            for since in (0.0, 5.0):
                                p = self.plan(limit=lim, adaptive=ad, state=st, on_home=home,
                                              app_active=act, since_interaction=since)
                                self.assertTrue(1 <= p.fps <= lim)
                                self.assertGreaterEqual(p.bg_every, 1)


class HighFpsSettingTests(unittest.TestCase):
    def cfg(self, **perf):
        s = AppSettings()
        for k, v in perf.items():
            setattr(s.performance, k, v)
        return AnimationConfig.from_settings(s)

    def test_slider_limit_applies(self):
        self.assertEqual(self.cfg(fps_limit=120).fps, 120)

    def test_limits_below_cap_are_untouched(self):
        self.assertEqual(self.cfg(fps_limit=24).fps, 24)

    def test_eco_still_wins(self):
        self.assertLessEqual(self.cfg(fps_limit=120, eco_mode=True).fps, 20)


if __name__ == "__main__":
    unittest.main()

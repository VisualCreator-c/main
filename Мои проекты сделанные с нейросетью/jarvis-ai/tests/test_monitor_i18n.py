import unittest

from jarvisai.i18n.strings import EN, RU, STRINGS, Translator
from jarvisai.system.monitor import (ResourceMonitor, aggregate_gpu_engines, format_percent,
                                     format_ram)

LUID_A = "luid_0x00000000_0x0000D2B9"
LUID_B = "luid_0x00000000_0x0000AAAA"


def path(pid, luid, eng, typ):
    return rf"\GPU Engine(pid_{pid}_{luid}_phys_0_eng_{eng}_engtype_{typ})\Utilization Percentage"


class GpuAggregateTests(unittest.TestCase):
    def test_sums_per_engine_type_and_takes_busiest(self):
        vals = {path(1, LUID_A, 0, "3D"): 30.0, path(2, LUID_A, 0, "3D"): 25.0,
                path(3, LUID_A, 1, "VideoDecode"): 10.0}
        self.assertEqual(aggregate_gpu_engines(vals), 55.0)

    def test_separate_adapters_not_summed(self):
        vals = {path(1, LUID_A, 0, "3D"): 40.0, path(1, LUID_B, 0, "3D"): 70.0}
        self.assertEqual(aggregate_gpu_engines(vals), 70.0)

    def test_capped_and_empty(self):
        self.assertEqual(aggregate_gpu_engines({path(1, LUID_A, 0, "3D"): 80.0,
                                                path(2, LUID_A, 0, "3D"): 80.0}), 100.0)
        self.assertIsNone(aggregate_gpu_engines({}))
        self.assertIsNone(aggregate_gpu_engines({"garbage": 5.0}))

    def test_negative_values_ignored(self):
        self.assertEqual(aggregate_gpu_engines({path(1, LUID_A, 0, "3D"): -5.0}), 0.0)


class MonitorTests(unittest.TestCase):
    def test_chat_reports_only_counters_for_model_process(self):
        from unittest.mock import Mock, patch
        from jarvisai.system import monitor

        pdh = Mock()
        pdh.ExpandCounterPath.return_value = [path(18, LUID_A, 0, "3D"), path(81, LUID_A, 0, "3D")]
        pdh.GetFormattedCounterValue.return_value = (0, 32.0)
        proc = Mock(pid=18)
        proc.cpu_percent.return_value = 80.0
        chat = monitor.ChatProcessMonitor()
        with patch.object(monitor.sys, "platform", "win32"), patch.dict(
                monitor.sys.modules, win32pdh=pdh), patch.object(
                monitor.psutil, "Process", return_value=proc), patch.object(
                monitor.psutil, "cpu_count", return_value=8):
            self.assertEqual(chat.sample(18, gpu_enabled=True), monitor.ProcessLoad())
            self.assertEqual(chat.sample(18, gpu_enabled=True), monitor.ProcessLoad(10.0, 32.0))
            pdh.AddCounter.assert_called_once_with(pdh.OpenQuery.return_value, path(18, LUID_A, 0, "3D"))
            self.assertEqual(chat.sample(None, gpu_enabled=False), monitor.ProcessLoad())
            pdh.CloseQuery.assert_called_once()

    def test_real_sample_is_sane(self):
        snap = ResourceMonitor().sample()
        self.assertTrue(0.0 <= snap.cpu_percent <= 100.0)
        self.assertTrue(0.0 <= snap.ram_percent <= 100.0)
        self.assertGreater(snap.ram_total_gb, 0.0)
        self.assertLessEqual(snap.ram_used_gb, snap.ram_total_gb)
        # GPU: None («Н/Д») либо реальное значение 0..100 (на ПК с видеокартой NVIDIA/Windows)
        self.assertTrue(snap.gpu_percent is None or 0.0 <= snap.gpu_percent <= 100.0)

    def test_snapshot_has_no_temperature_field(self):
        from dataclasses import fields
        from jarvisai.system.monitor import ResourceSnapshot
        self.assertFalse([f for f in fields(ResourceSnapshot) if "temp" in f.name.lower()])

    def test_formatting(self):
        self.assertEqual(format_percent(None, "Н/Д"), "Н/Д")
        self.assertEqual(format_percent(12.4, "Н/Д"), "12%")
        self.assertEqual(format_ram(5.43, 16.0, "Н/Д"), "5.4 / 16 GB")
        self.assertEqual(format_ram(None, 16.0, "N/A"), "N/A")


class I18nTests(unittest.TestCase):
    def test_same_keys_in_both_languages(self):
        self.assertEqual(set(RU), set(EN))

    def test_no_empty_strings(self):
        for lang, table in STRINGS.items():
            for k, v in table.items():
                self.assertTrue(v.strip(), f"{lang}:{k}")

    def test_no_temperature_strings(self):
        for table in STRINGS.values():
            for k, v in table.items():
                self.assertNotIn("temp", k.lower())
                self.assertNotIn("температур", v.lower())

    def test_translator_switch_and_fallback(self):
        t = Translator("ru")
        self.assertEqual(t.t("res.na"), "Н/Д")
        t.set_language("en")
        self.assertEqual(t.t("res.na"), "N/A")
        t.set_language("de")  # неизвестный язык → русский
        self.assertEqual(t.lang, "ru")
        self.assertEqual(t.t("no.such.key"), "no.such.key")


if __name__ == "__main__":
    unittest.main()

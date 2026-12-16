import unittest

from jarvisai.core.context import ApproxTokenCounter, ContextManager


class CounterTests(unittest.TestCase):
    def test_cyrillic_costs_more_per_char(self):
        c = ApproxTokenCounter()
        self.assertGreater(c.count("п" * 100), c.count("p" * 100))
        self.assertEqual(c.count(""), 0)


class ContextTests(unittest.TestCase):
    def make(self, **kw):
        self.sink = []
        params = dict(max_tokens=1000, reserve_for_output=200, history_sink=self.sink.append,
                      keep_recent=3)
        params.update(kw)
        return ContextManager(**params)

    def test_usage_counts_overhead_and_entries(self):
        cm = self.make(overhead_tokens=100)
        cm.add("user", "a" * 40)  # 10 токенов
        u = cm.usage()
        self.assertEqual(u.used, 110)
        self.assertEqual(u.limit, 1000)
        self.assertEqual(u.free_for_prompt, 1000 - 200 - 110)

    def test_full_history_survives_compression(self):
        cm = self.make()
        for i in range(60):
            cm.add("user", f"сообщение номер {i} " + "x" * 60)
        self.assertEqual(len(self.sink), 60)  # ничего не потеряно в полной истории
        u = cm.usage()
        self.assertLessEqual(u.used, 800)     # окно не превышено
        roles = [e.role for e in cm.build()]
        self.assertIn("summary", roles)
        self.assertLess(len(cm.build()), 60)

    def test_recent_entries_kept_and_last_message_never_evicted(self):
        cm = self.make()
        for i in range(60):
            cm.add("user", f"m{i} " + "x" * 80)
        last = cm.add("user", "ПОСЛЕДНЕЕ " + "y" * 80)
        self.assertIn(last, cm.build())

    def test_pinned_never_compressed(self):
        cm = self.make()
        pin = cm.add("system", "важно: имя пользователя Анна", pinned=True)
        for i in range(80):
            cm.add("user", f"m{i} " + "x" * 80)
        self.assertIn(pin, cm.build())
        self.assertEqual(cm.build()[0], pin)

    def test_summary_is_bounded(self):
        cm = self.make()
        for i in range(400):
            cm.add("user", f"m{i} " + "x" * 80)
        summ = [e for e in cm.build() if e.role == "summary"][0]
        self.assertLessEqual(summ.tokens, int(800 * 0.15) + 1)

    def test_lowering_limit_compresses(self):
        cm = self.make(max_tokens=10_000, reserve_for_output=1000)
        for i in range(100):
            cm.add("user", f"m{i} " + "x" * 80)
        before = cm.usage().used
        with self.assertRaises(ValueError):
            cm.set_limit(1000)  # окно не может быть не больше резерва под ответ
        cm.set_limit(2000)
        self.assertLess(cm.usage().used, before)
        self.assertFalse(cm.usage().over_limit)

    def test_two_instances_are_independent(self):
        a, b = self.make(), self.make(max_tokens=5000)
        for i in range(60):
            a.add("user", "x" * 80)
        self.assertEqual(b.usage().used, 0)
        self.assertEqual(b.build(), [])

    def test_invalid_reserve(self):
        with self.assertRaises(ValueError):
            ContextManager(max_tokens=100, reserve_for_output=100)


if __name__ == "__main__":
    unittest.main()

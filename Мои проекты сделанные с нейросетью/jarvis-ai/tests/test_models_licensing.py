import unittest

from jarvisai.licensing.tiers import LIMITS, System, Tier, allowed_contexts, resolve_context
from jarvisai.models.memory_estimator import (GIB, ModelArch, context_supported, estimate_ram,
                                              fit_verdict, kv_cache_bytes)

QWEN_1_5B_LIKE = ModelArch(n_layers=28, n_kv_heads=2, head_dim=128,
                           file_size_bytes=1_100_000_000, max_context=32_768)
LLAMA_8B_LIKE = ModelArch(n_layers=32, n_kv_heads=8, head_dim=128,
                          file_size_bytes=4_900_000_000, max_context=131_072)


class MemoryTests(unittest.TestCase):
    def test_kv_cache_formula(self):
        self.assertEqual(kv_cache_bytes(QWEN_1_5B_LIKE, 1), 28_672)
        self.assertEqual(kv_cache_bytes(QWEN_1_5B_LIKE, 32_768), 28_672 * 32_768)
        self.assertEqual(kv_cache_bytes(LLAMA_8B_LIKE, 1), 131_072)

    def test_quantized_kv_is_smaller(self):
        f16 = kv_cache_bytes(LLAMA_8B_LIKE, 98_000, "f16")
        q8 = kv_cache_bytes(LLAMA_8B_LIKE, 98_000, "q8_0")
        q4 = kv_cache_bytes(LLAMA_8B_LIKE, 98_000, "q4_0")
        self.assertGreater(f16, q8)
        self.assertGreater(q8, q4)
        self.assertAlmostEqual(f16 / GIB, 11.96, places=1)

    def test_unknown_kv_type(self):
        with self.assertRaises(ValueError):
            kv_cache_bytes(QWEN_1_5B_LIKE, 10, "q2")

    def test_context_support_and_verdicts(self):
        self.assertTrue(context_supported(QWEN_1_5B_LIKE, 32_000)[0])
        self.assertFalse(context_supported(QWEN_1_5B_LIKE, 48_000)[0])
        est = estimate_ram(QWEN_1_5B_LIKE, 32_000)
        self.assertEqual(fit_verdict(est, 16 * GIB), "ok")
        self.assertEqual(fit_verdict(est, int(est.total * 1.1)), "tight")
        self.assertEqual(fit_verdict(est, est.total - 1), "too_large")


class TierTests(unittest.TestCase):
    def test_free_is_fixed(self):
        self.assertEqual(resolve_context(Tier.FREE, System.CORE, 48_000), 28_000)
        self.assertEqual(resolve_context(Tier.FREE, System.LLM, 98_000), 32_000)
        self.assertIsNone(LIMITS[Tier.FREE].max_installed_llms)
        self.assertTrue(LIMITS[Tier.FREE].full_model_catalog)

    def test_pro_choices(self):
        self.assertEqual(resolve_context(Tier.PRO, System.CORE, 48_000), 48_000)
        self.assertEqual(resolve_context(Tier.PRO, System.CORE, 40_000), 32_000)
        self.assertEqual(resolve_context(Tier.PRO, System.LLM, 98_000), 98_000)
        self.assertEqual(allowed_contexts(Tier.PRO, System.LLM), (32_000, 48_000, 64_000, 98_000))

    def test_model_limit_clamps(self):
        self.assertEqual(resolve_context(Tier.PRO, System.LLM, 98_000, model_max=32_768), 32_000)
        with self.assertRaises(ValueError):
            resolve_context(Tier.PRO, System.LLM, 98_000, model_max=8_192)

    def test_core_is_never_gated_by_features(self):
        # Core доступен в обоих тарифах: у обоих есть хотя бы одно окно
        for tier in Tier:
            self.assertTrue(allowed_contexts(tier, System.CORE))


if __name__ == "__main__":
    unittest.main()

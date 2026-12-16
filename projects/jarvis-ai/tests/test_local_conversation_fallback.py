from __future__ import annotations

import unittest

from jarvisai.agent.local_fallback import LocalConversationFallback


class FakeModelManager:
    def __init__(self, *, installed: bool = True, allowed: bool = True) -> None:
        self.installed = installed
        self.allowed = allowed
        self.calls = []

    def catalog(self):
        if not self.allowed:
            return []
        return [{"id": "jarvis-nano", "installed": self.installed}]

    def chat(self, model_id, messages, timeout=120, progress=None, *, system_prompt=None):
        self.calls.append({"model": model_id, "messages": messages, "timeout": timeout,
                           "system_prompt": system_prompt})
        return "Ответ локальной модели"


class LocalConversationFallbackTests(unittest.TestCase):
    def test_uses_only_selected_installed_catalog_model(self):
        manager = FakeModelManager()
        fallback = LocalConversationFallback(manager, lambda: "jarvis-nano", lambda: 45)
        self.assertEqual(fallback("Почему небо голубое?", "ru"), "Ответ локальной модели")
        self.assertEqual(len(manager.calls), 1)
        call = manager.calls[0]
        self.assertEqual(call["model"], "jarvis-nano")
        self.assertEqual(call["timeout"], 45)
        self.assertEqual(call["messages"], [{"role": "user", "content": "Почему небо голубое?"}])
        self.assertIn("NO tools", call["system_prompt"])
        self.assertIn("never claim", call["system_prompt"])

    def test_does_not_download_or_call_model_when_not_installed(self):
        manager = FakeModelManager(installed=False)
        fallback = LocalConversationFallback(manager, lambda: "jarvis-nano")
        self.assertIsNone(fallback("Расскажи анекдот", "ru"))
        self.assertEqual(manager.calls, [])

    def test_does_not_use_model_hidden_by_entitlement_catalog(self):
        manager = FakeModelManager(allowed=False)
        fallback = LocalConversationFallback(manager, lambda: "jarvis-nano")
        self.assertIsNone(fallback("Hello", "en"))
        self.assertEqual(manager.calls, [])

    def test_keeps_short_in_memory_conversation_context(self):
        manager = FakeModelManager()
        fallback = LocalConversationFallback(manager, lambda: "jarvis-nano", history_turns=2)
        fallback("Меня зовут Алекс", "ru")
        fallback("Как меня зовут?", "ru")
        self.assertEqual(len(manager.calls[1]["messages"]), 3)
        self.assertEqual(manager.calls[1]["messages"][0]["content"], "Меня зовут Алекс")
        self.assertEqual(manager.calls[1]["messages"][1]["content"], "Ответ локальной модели")

    def test_model_failure_is_non_fatal(self):
        class FailingManager(FakeModelManager):
            def chat(self, *args, **kwargs):
                raise RuntimeError("model is unavailable")

        fallback = LocalConversationFallback(FailingManager(), lambda: "jarvis-nano")
        self.assertIsNone(fallback("Привет", "ru"))

    def test_empty_input_is_ignored(self):
        manager = FakeModelManager()
        fallback = LocalConversationFallback(manager, lambda: "jarvis-nano")
        self.assertIsNone(fallback("   ", "ru"))
        self.assertEqual(manager.calls, [])


if __name__ == "__main__":
    unittest.main()

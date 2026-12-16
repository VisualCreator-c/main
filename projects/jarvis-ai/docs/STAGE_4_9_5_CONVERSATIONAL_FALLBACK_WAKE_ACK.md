# Stage 4.9.5 — conversational fallback and varied wake acknowledgements

## Conversational fallback for unfamiliar requests

Jarvis Core remains the deterministic command router. If NLU returns `UNKNOWN` or `chat.other`, or the planner recognizes an intent but reports that the corresponding tool is unavailable in this build, Core can call an optional text-only `LocalConversationFallback`.

The fallback uses only the currently selected, already-installed model that is visible in the entitlement-filtered local model catalog. It never downloads a model and does not receive the tool registry, executor, Windows automation APIs, or any tool-calling interface. It receives the original user utterance, a restrictive system prompt, and a short in-memory conversation history. The prompt requires it to answer in the user's language, remain concise, avoid inventing live data, and never claim that a computer action was performed. All actual computer actions continue through the existing deterministic Jarvis Core and its confirmation/gating path. Entitlement denials from the executor are not sent to the fallback and cannot be bypassed by it.

If the selected model is missing, not installed, hidden by the current plan, or unavailable at inference time, Core returns a clear message explaining that a local model must be installed in AI Chat for open-ended answers. This fallback does not automatically install models or change the selected model.

The fallback is configured in `app.py` and uses the same `LocalModelManager` instance as AI Chat. Its context is in-memory only, bounded to a few recent turns, and cleared by `JarvisCore.clear_history()`.

## Wake-word acknowledgements

When the wake word is detected, the controller waits for the current command-capture window to finish before speaking. If a command is present in the same utterance (for example, “Джарвис, открой браузер”), no acknowledgement is spoken over it. If the wake word was spoken alone and the command capture ends with no speech, Jarvis selects a varied short acknowledgement, such as “Да, сэр?”, “Я тут.” or “Слушаю вас.” It then reopens command listening after TTS completes. If TTS is unavailable or muted, command listening is reopened without speaking.

Acknowledgements are selected from separate Russian and English phrase pools and avoid immediate repetition. Manual empty listens do not trigger a wake acknowledgement. A voice-worker error invalidates the pending wake acknowledgement so that a stale acknowledgement cannot leak into a later manual listen.

## Speech language

When a fallback/model response is spoken, the TTS language is selected from the user's original utterance rather than from the generated answer. This avoids selecting the wrong voice if a small model replies in a different language than requested.

## Safety boundaries and limitations

- The local model fallback is conversational only; it cannot invoke tools or execute code.
- Recognized supported commands continue through deterministic NLU, planner, executor, entitlement gate and confirmations.
- The fallback uses an already-installed model selected in settings. On FREE, the model catalog limits the available choice to Jarvis Nano.
- Without an installed/available model, unfamiliar questions receive an explanatory fallback message rather than an invented answer.
- Small local models may misunderstand nuanced questions or hallucinate. Do not rely on them for high-stakes decisions or live information.
- Wake acknowledgements are emitted only after a wake-only capture, not immediately at wake detection, to avoid interrupting a command spoken in the same utterance.
- Actual local inference, microphone, Vosk, SAPI5 TTS and Windows behavior require validation on the target Windows machine. Automated tests in the development environment use fakes/mocks for these integrations.

## Verification

Targeted automated tests cover local-model selection and entitlement visibility, unavailable-model fallback, bounded in-memory context, no tool execution from the LLM fallback, varied RU/EN acknowledgements, wake-only acknowledgement behavior, suppression when a command follows the wake word in the same utterance, no acknowledgement for a manual empty listen, and clearing stale acknowledgement state after a worker error.

# Developer-only LLM Context Testing (TEMPORARY)

Settings → **Developer Tools → LLM Context Testing** lets a developer try local-LLM context lengths from
**4,000 to 256,000 tokens** on the machine JarvisAI is running on. It exists only in development builds.
It is not a subscription feature and does not touch the FREE/PRO/MAX matrix (`licensing/tiers.py`) or Jarvis Core's
context settings.

## What "tested" means in this document

| Claim | Status |
|---|---|
| Limit calculation, GGUF parsing, estimation formulas, apply/rollback logic, persistence, gating | **Tested** by `tests/test_dev_context_testing.py` with mocked hardware, a fake `llama-server` process/HTTP boundary and synthetic metadata-only GGUF files |
| Behaviour on real Windows hardware (registry, PDH, kernel32, NVML, `nvidia-smi`) | **Not tested** (the code was written and run only in a Linux environment) |
| Memory numbers matching the real footprint of `llama-server.exe` | **Theoretical estimate**, not measured |
| Qt panel layout/behaviour | Static checks only here; a real-Qt test is included and is **skipped** when PySide6 is absent |
| Real inference at 256K | **Not performed.** No model/PC combination was tested |

## How it works

1. **Hardware** is detected inside JarvisAI at runtime (`context_testing/hardware.py`): RAM total/available (psutil),
   GPU name/VRAM (NVML → `nvidia-smi` for NVIDIA; Windows display-adapter registry keys for AMD/Intel; CIM name as a
   last resort; free VRAM via PDH only when a single adapter is unambiguous), CPU name, cores and AVX features
   (registry / `IsProcessorFeaturePresent` / `/proc/cpuinfo`), and driver components present (`nvcuda.dll`,
   `vulkan-1.dll`). Anything that cannot be read is reported as *unavailable*; no values are assumed.
2. **The model** is inspected from its real GGUF file (`context_testing/gguf_meta.py`, header/KV block only):
   architecture, name, quantization (`general.file_type`), layers, KV heads (also per-layer arrays), key/value
   lengths, trained context length, RoPE scaling keys, sliding window, SSM keys, vocabulary size, file size.
3. **Limits** (`context_testing/planner.py`) are computed from the model, current RAM/VRAM and the installed runtime.
4. **Apply** (`context_testing/service.py`) validates, restarts the model with the chosen context and, only if it
   starts, persists the choice.

## Limit calculation

* Theoretical range: 4,000–256,000 (decimal K). Presets: 4K, 8K, 16K, 32K, 64K, 128K, 192K, 256K (= 4,000 … 256,000).
* `ceiling = min(256,000, model-supported context)`. The model-supported value is the GGUF `*.context_length`
  as stored. **No RoPE/YaRN scaling flags are ever passed**, so a model trained for 40,960 tokens is capped at 40,960.
  If the metadata has no context length, the ceiling is the conservative fallback (4,096).
* Memory (`context_testing/memory.py`) — per model, never one constant:
  * KV cache = Σ over attention layers of `kv_heads × (key_len + value_len) × bytes(cache type)` × padded context
    (llama.cpp pads to a multiple of 256). Hybrid models use the per-layer KV-head array (0 = no cache) or
    `full_attention_interval`. Recurrent state (Mamba/RWKV-style) is a constant. Cache precision is `f16`
    because JarvisAI passes no cache-type flags to `llama-server`.
  * Weights = GGUF file size (so quantization is accounted for). Compute buffers = 256 MiB + 5 % of resident weights + a
    mask term. Partial GPU offload splits weights/KV between RAM and VRAM by layer fraction.
* Budgets: `available RAM (+ memory held by the currently running server, which a reload frees)` minus a reserve of
  `max(2 GiB, 10 % of installed RAM)` for Windows and other programs. **Effective maximum** = largest context whose
  estimate fits that budget. **Recommended maximum** uses 85 % of it. The recommended value is the largest preset not
  above that. Presets above the effective maximum are disabled with a reason (model limit vs memory); presets above the
  recommended maximum are enabled but marked risky.
* The slider/numeric input are bounded by the effective maximum. A stored selection is never silently lowered: if it is
  not valid for the current model/PC, the model runs at the default 4,096 and the UI says so; the stored value stays.
* GPU: the bundled runtime (`llama-…-bin-win-cpu-x64`) is a **CPU-only build**, so `--n-gpu-layers 0` and everything
  runs from RAM. A GPU with little VRAM is therefore not penalised. The offload planner (largest context, then most
  layers) activates only if the runtime build name indicates a GPU backend and free VRAM is known; this path is
  covered by unit tests with a mocked runtime but cannot run with the shipped runtime.

## How the selected context reaches llama.cpp

`LocalModelManager` (`chat/local_models.py`) now builds `--ctx-size` from `LaunchOptions` (default 4,096 and
`--n-gpu-layers 0`, i.e. identical to before). In development builds `MainWindow` installs
`ContextTestingService.launch_options_for` as the manager's context provider, so every server start (including the first
chat message after restart) uses the stored context if it is valid. **Apply** calls `reload_with_context`, which stops
the server and starts it with the new options, refuses while a request is in flight, then asks the running server for
its real `n_ctx` (`GET /props`) and shows the configuration actually in effect. Generation limits (`limits_for`) and
history budgeting use the active server's context.

Failures: the real exit code and `server.log` tail are classified (`chat/startup_failure.py`: out of memory, context
rejected, model load error, timeout, crash, unknown). The new value is not persisted, the previous
working value stays stored, JarvisAI does not crash, and the next chat start uses the previous configuration.

## Known estimation limitations

* Estimates are not measurements; non-flash-attention score buffers, sliding-window/MLA shortcuts of specific
  architectures, allocator overhead and Windows page-file behaviour are not modelled. Unverified architectures are
  flagged "estimate". The real test is the model starting.
* Failure-classification keywords are heuristics and were not checked against logs of the pinned runtime build.
* Very large contexts make prompt processing on CPU very slow; the chat request timeout (max 300 s) may cut long prompts.
* `GET /props` confirmation depends on the server build; "not confirmed" is shown when it does not answer.
* The estimate assumes 16-bit KV cache; the existing `context.llm_kv_cache_type` setting is not wired to the runtime.

## Enabling and disabling

The feature is controlled by `BUILD_CHANNEL` in `src/jarvisai/build_flags.py`.

```
python scripts/build_channel.py status
python scripts/build_channel.py set development   # feature available
python scripts/build_channel.py set production    # feature inert
python scripts/build_channel.py check-release     # exit code 1 unless BUILD_CHANNEL == "production"
```

The source tree delivered with this task has `BUILD_CHANNEL = "development"`. In `production`: the Settings card is not
built. `ContextTestingService` plans the ordinary chat context from the model and available memory. Developer
`apply()` returns `DEVELOPER_DISABLED`, `launch_options_for()` ignores the developer override, and
`AppSettings.sanitize()` resets both developer context fields to 0 on load/save.
The environment variable `JARVISAI_DEVELOPER_TOOLS=0` can additionally switch the feature off in a development build; no
environment variable or settings file can switch it on in a production build.

**Before a public release:** run `python scripts/build_channel.py set production` and make `check-release` part of the
packaging step.

### Removing the feature completely

1. Delete `src/jarvisai/context_testing/`, `src/jarvisai/ui/pages/dev_context_card.py`,
   `src/jarvisai/i18n/dev_context_strings.py`, `src/jarvisai/build_flags.py`, `scripts/build_channel.py`,
   `tests/test_dev_context_testing.py`, `tests/dev_context_helpers.py`.
2. `settings/schema.py`: remove the `gate` import, `DeveloperSettings`, `AppSettings.developer` and its `sanitize()` block.
3. `ui/main_window.py`: remove the `context_testing` block before `SettingsPage(...)`, the `developer_context=` argument,
   and the two `settings_page.*developer_context` calls.
4. `ui/pages/settings_page.py`: remove the `developer_context` parameter, the marked panel block, `refresh_developer_context`,
   `shutdown_developer_context` and the `retranslate` lines.
5. `i18n/strings.py`: remove the `DEV_RU`/`DEV_EN` import and updates.
6. The `LaunchOptions`/provider/in-flight code in `chat/local_models.py`, `chat/startup_failure.py` and `ChatPage.is_busy`
   are generic and inert without a provider; they may stay.

"""Compute local chat context and manage explicit developer context tests."""
from __future__ import annotations

import dataclasses
import enum
import logging
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from jarvisai.chat.local_models import (LaunchOptions, LocalModelBusyError, LocalModelError, LocalModelManager,
                                        RUNTIME_BUILDS, VULKAN_BUILD)
from jarvisai.chat.startup_failure import StartupFailure, classify_startup_failure
from jarvisai.context_testing.gate import developer_context_enabled
from jarvisai.context_testing.gguf_meta import GgufError, ModelFacts, read_model_facts
from jarvisai.context_testing.hardware import HardwareDetector, HardwareInfo
from jarvisai.context_testing.planner import (DEFAULT_CONTEXT, MAX_CONTEXT, MIN_CONTEXT, ContextLimits,
                                              RuntimeCapabilities, compute_limits, detect_runtime_capabilities)
from jarvisai.licensing.tiers import LIMITS, chat_context_presets
from jarvisai.settings.schema import AppSettings

log = logging.getLogger(__name__)
AUTO_CONTEXT_TARGET = 16_000
KV_TYPE = "f16"   # JarvisAI passes no cache-type flags to llama-server, so the runtime default (f16) is what runs


class ApplyStatus(str, enum.Enum):
    APPLIED = "applied"
    DEVELOPER_DISABLED = "developer_disabled"
    INVALID_VALUE = "invalid_value"
    EXCEEDS_LIMIT = "exceeds_limit"
    MODEL_UNAVAILABLE = "model_unavailable"
    BUSY = "busy"
    STARTUP_FAILED = "startup_failed"


@dataclass(frozen=True)
class ApplyResult:
    status: ApplyStatus
    requested: int | None
    active_context: int | None = None          # n_ctx the running server really uses after this call
    effective_max: int | None = None
    failure: StartupFailure | None = None
    runtime: dict | None = None
    confirmed_by_server: bool | None = None    # None = server did not answer /props
    server_reported_ctx: int | None = None
    previous_working: int = 0


@dataclass(frozen=True)
class ContextView:
    enabled: bool
    model_id: str
    facts: ModelFacts | None
    facts_error: str | None
    hardware: HardwareInfo | None
    capabilities: RuntimeCapabilities
    limits: ContextLimits
    stored_override: int
    active: dict | None
    notice: str | None                         # e.g. stored selection not valid for this model/PC


def _default_rss(pid: int) -> int | None:
    try:
        import psutil
        return int(psutil.Process(pid).memory_info().rss)
    except Exception:
        return None


class ContextTestingService:
    def __init__(self, settings: AppSettings, manager: LocalModelManager, *, detector: HardwareDetector | None = None,
                 request_save: Callable[[], None] | None = None, busy_check: Callable[[], bool] | None = None,
                 model_path: Callable[[str], Path | None] | None = None,
                 capabilities: RuntimeCapabilities | None = None, rss_reader: Callable[[int], int | None] | None = None,
                 enabled: Callable[[], bool] = developer_context_enabled) -> None:
        self._s, self._m = settings, manager
        self._detector = detector or HardwareDetector()
        self._save = request_save or (lambda: None)
        self._busy = busy_check or (lambda: False)
        self._model_path = model_path or self._default_model_path
        self._caps = capabilities or detect_runtime_capabilities(RUNTIME_BUILDS[0].asset_name)
        self._rss = rss_reader or _default_rss
        self._enabled = enabled
        self._hw: HardwareInfo | None = None
        self._facts_cache: dict[tuple, tuple[ModelFacts | None, str | None]] = {}
        self._notice: str | None = None
        self._lock = threading.RLock()

    # ------------------------------------------------------------------ basics
    @property
    def enabled(self) -> bool:
        return bool(self._enabled())

    def _default_model_path(self, model_id: str) -> Path | None:
        try:
            path = self._m.model_path(model_id)
        except Exception:
            return None
        return path if path and Path(path).exists() else None

    def refresh_hardware(self) -> HardwareInfo:
        hw = self._detector.detect()
        with self._lock:
            self._hw = hw
        return hw

    def _planning_hardware(self, *, gpu: bool = False) -> HardwareInfo:
        with self._lock:
            hw = self._hw
        if hw is None:
            hw = self.refresh_hardware() if gpu or self._caps.gpu_offload else HardwareInfo(None, None)
        total, avail, problem = self._detector.memory()
        if problem is None:
            return hw.with_memory(total, avail)
        return hw.with_memory(None, None)

    def model_facts(self, model_id: str) -> tuple[ModelFacts | None, str | None]:
        path = self._model_path(model_id)
        if path is None:
            return None, "model_not_installed"
        try:
            st = Path(path).stat()
            key = (str(path), st.st_size, st.st_mtime_ns)
        except OSError:
            return None, "model_not_installed"
        with self._lock:
            if key in self._facts_cache:
                return self._facts_cache[key]
        try:
            result: tuple[ModelFacts | None, str | None] = (read_model_facts(path), None)
        except GgufError as exc:
            result = (None, f"gguf_error: {exc}")
        with self._lock:
            self._facts_cache = {key: result}
        return result

    def _resident(self) -> int:
        pid = self._m.server_pid()
        return (self._rss(pid) or 0) if pid else 0

    def limits(self, model_id: str) -> tuple[ContextLimits, ModelFacts | None, str | None, HardwareInfo]:
        facts, err = self.model_facts(model_id)
        hw = self._planning_hardware()
        return compute_limits(facts, hw, self._caps, kv_type=KV_TYPE, server_resident_bytes=self._resident()), facts, err, hw

    def view(self, model_id: str) -> ContextView:
        limits, facts, err, _ = self.limits(model_id)
        with self._lock:
            hw, notice = self._hw, self._notice
        return ContextView(self.enabled, model_id, facts, err, hw, self._caps, limits,
                           self._s.developer.llm_context_override, self._m.active_runtime_config(), notice)

    # ------------------------------------------------- hook used by LocalModelManager at every server start
    def launch_options_for(self, model_id: str) -> LaunchOptions | None:
        if not self.enabled:
            return None
        pref = self._s.developer.llm_context_override
        if not pref:
            self._notice = None
            return None
        limits, facts, facts_error, _ = self.limits(model_id)
        if facts is not None and MIN_CONTEXT <= pref <= MAX_CONTEXT:
            self._notice = None
            return LaunchOptions(pref, limits.gpu_layers)
        self._notice = f"selection_not_valid:{pref}:{limits.effective_max}"
        if facts is None:
            # effective max 0 here means "no model facts" (file missing / GGUF unreadable), NOT a memory limit.
            log.warning("stored developer context %s ignored for %s: model facts unavailable (%s); using default %s",
                        pref, model_id, facts_error or "model_not_inspected", DEFAULT_CONTEXT)
            return None
        log.warning("stored developer context %s is not valid for %s (effective max %s); using default %s",
                    pref, model_id, limits.effective_max, DEFAULT_CONTEXT)
        return None

    def limits_for_mode(self, model_id: str, compute_mode: str | None):
        if compute_mode in ("gpu", "hybrid"):
            facts, _ = self.model_facts(model_id)
            layers = (facts.n_layers or 0) if facts else 0
            gpu_layers = layers if compute_mode == "gpu" else layers // 2
            hw = self._planning_hardware(gpu=True)
            caps = detect_runtime_capabilities(VULKAN_BUILD.asset_name)
            limits = compute_limits(facts, hw, caps, kv_type=KV_TYPE,
                                    server_resident_bytes=self._resident(), gpu_layer_target=gpu_layers)
        elif compute_mode == "cpu":
            facts, _ = self.model_facts(model_id)
            hw = self._planning_hardware()
            limits = compute_limits(facts, hw, detect_runtime_capabilities("cpu"), kv_type=KV_TYPE,
                                    server_resident_bytes=self._resident())
        else:
            limits, _, _, _ = self.limits(model_id)
        return limits

    def chat_launch_options_for(self, model_id: str, *, developer_override: bool = True,
                                compute_mode: str | None = None) -> LaunchOptions:
        """Plan the window for the engine that will actually load the chat model."""
        if developer_override and self.enabled and self._s.developer.llm_context_override:
            override = self.launch_options_for(model_id)
            if override is not None:
                return override
        limits = self.limits_for_mode(model_id, compute_mode)
        plan = LIMITS[self._m.tier]
        requested = self._s.chat.context_tokens if plan.context_configurable else 0
        ceiling = min(DEFAULT_CONTEXT, limits.model_max or DEFAULT_CONTEXT)
        manual = requested in chat_context_presets(self._m.tier)
        if manual:
            # Always try the selected window before considering a smaller allocation.
            ceiling = min(requested, limits.model_max or requested)
        elif limits.fits_minimum and limits.memory_known and limits.recommended:
            ceiling = min(AUTO_CONTEXT_TARGET, limits.recommended)

        retry_windows = ()
        if manual and limits.hardware_max is not None and limits.effective_max < ceiling:
            if DEFAULT_CONTEXT < limits.effective_max:
                retry_windows = (limits.effective_max,)
        elif manual:
            retry_windows = tuple(n for n in (64_000, 48_000, 32_000, 16_000, 8_000) if n < ceiling)
        return LaunchOptions(n_ctx=max(512, ceiling), n_gpu_layers=limits.gpu_layers,
                             retry_default=ceiling > DEFAULT_CONTEXT, retry_windows=retry_windows)

    # ------------------------------------------------------------------ apply
    def apply(self, model_id: str, requested, progress=None) -> ApplyResult:
        if not self.enabled:
            return ApplyResult(ApplyStatus.DEVELOPER_DISABLED, None)
        if isinstance(requested, bool) or not isinstance(requested, int) or not MIN_CONTEXT <= requested <= MAX_CONTEXT:
            return ApplyResult(ApplyStatus.INVALID_VALUE, requested if isinstance(requested, int) else None)
        previous = self._s.developer.last_working_context
        if self._busy():
            return ApplyResult(ApplyStatus.BUSY, requested, previous_working=previous)
        limits, facts, _, _ = self.limits(model_id)
        if facts is None:
            return ApplyResult(ApplyStatus.MODEL_UNAVAILABLE, requested, previous_working=previous)
        options = LaunchOptions(requested, limits.gpu_layers)
        try:
            runtime = self._m.reload_with_context(model_id, options, progress)
        except LocalModelBusyError:
            return ApplyResult(ApplyStatus.BUSY, requested, previous_working=previous)
        except LocalModelError as exc:
            failure = exc.failure or classify_startup_failure(str(exc), None, requested_context=requested)
            # Settings are NOT touched: the last known working configuration stays stored. The server is stopped;
            # the next chat starts it again through launch_options_for() with that stored configuration.
            return ApplyResult(ApplyStatus.STARTUP_FAILED, requested, None, limits.effective_max, failure,
                               previous_working=previous)
        reported = self._m.confirm_active_context()
        confirmed = None if reported is None else (requested <= reported < requested + 256)
        active = runtime.get("n_ctx", requested)
        with self._lock:
            self._notice = None
            self._s.developer.llm_context_override = requested
            self._s.developer.last_working_context = requested
        self._save()
        return ApplyResult(ApplyStatus.APPLIED, requested, active, limits.effective_max, None, runtime, confirmed,
                           reported, previous)

"""Pure (Qt-free) view-model for the Developer Tools card: text lines, preset states, slider range, messages."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from jarvisai.context_testing.memory import estimate_memory
from jarvisai.context_testing.planner import DEFAULT_CONTEXT, MAX_CONTEXT, MIN_CONTEXT
from jarvisai.context_testing.service import ApplyResult, ApplyStatus, ContextView, KV_TYPE
from jarvisai.models.memory_estimator import GIB, MIB

T = Callable[[str], str]


def fmt_bytes(n: int | None, na: str) -> str:
    if n is None:
        return na
    return f"{n / GIB:.1f} GiB" if n >= GIB else f"{n / MIB:.0f} MiB"


def fmt_tokens(n: int | None, na: str) -> str:
    return na if n is None else f"{n:,}".replace(",", " ")


@dataclass(frozen=True)
class PresetVM:
    tokens: int
    label: str
    enabled: bool
    tooltip: str


@dataclass(frozen=True)
class CardVM:
    model_lines: tuple[str, ...]
    hardware_lines: tuple[str, ...]
    context_lines: tuple[str, ...]
    presets: tuple[PresetVM, ...]
    slider_min_k: int
    slider_max_k: int
    spin_min: int
    spin_max: int
    initial: int
    can_apply: bool
    warnings: tuple[str, ...]


def _f(t: T, key: str, **kw) -> str:
    return t(key).format(**kw)


def build_card(view: ContextView, t: T, selected: int | None = None) -> CardVM:
    na = t("dev.ctx.na")
    lim, facts, hw = view.limits, view.facts, view.hardware
    warnings: list[str] = []
    model_lines: list[str] = []
    if facts is not None:
        model_lines += [_f(t, "dev.ctx.model_name", name=facts.name or view.model_id, arch=facts.architecture),
                        _f(t, "dev.ctx.quant", quant=facts.quantization, size=fmt_bytes(facts.file_size, na)),
                        _f(t, "dev.ctx.model_max", value=fmt_tokens(facts.context_length, na))]
    elif view.facts_error == "model_not_installed":
        model_lines.append(t("dev.ctx.model_missing"))
    else:
        model_lines.append(_f(t, "dev.ctx.model_unreadable", error=view.facts_error or na))
    hw_lines: list[str] = []
    if hw is None:
        hw_lines.append(na)
    else:
        gpu = hw.primary_gpu
        if gpu is None:
            hw_lines.append(t("dev.ctx.no_gpu"))
        else:
            hw_lines += [_f(t, "dev.ctx.gpu", name=gpu.name or na),
                         _f(t, "dev.ctx.vram", total=fmt_bytes(gpu.vram_total, na), free=fmt_bytes(gpu.vram_free, na))]
        cpu = hw.cpu
        hw_lines.append(_f(t, "dev.ctx.cpu", name=cpu.name or na, phys=cpu.physical_cores or na,
                           logical=cpu.logical_cores or na,
                           features=", ".join(cpu.features) if cpu.features_known else na))
        hw_lines.append(_f(t, "dev.ctx.backends", value=", ".join(hw.gpu_backends) or na))
    total = hw.ram_total if hw else None
    avail = hw.ram_available if hw else None
    hw_lines.insert(0, _f(t, "dev.ctx.ram", total=fmt_bytes(total, na), free=fmt_bytes(avail, na)))
    caps = view.capabilities
    hw_lines.append(_f(t, "dev.ctx.runtime", build=caps.build, offload="yes" if caps.gpu_offload else "no"))
    if not caps.gpu_offload:
        hw_lines.append(t("dev.ctx.runtime_cpu_only"))
    sel = selected if selected is not None else (view.stored_override or lim.recommended or DEFAULT_CONTEXT)
    ctx_lines = [_f(t, "dev.ctx.range", lo=fmt_tokens(MIN_CONTEXT, na), hi=fmt_tokens(MAX_CONTEXT, na)),
                 _f(t, "dev.ctx.hw_max", value=fmt_tokens(lim.recommended_max, na)),
                 _f(t, "dev.ctx.eff_max", value=fmt_tokens(lim.effective_max if lim.model_inspected else None, na)),
                 _f(t, "dev.ctx.recommended", value=fmt_tokens(lim.recommended, na)),
                 _f(t, "dev.ctx.selected", value=fmt_tokens(sel, na))]
    if facts is not None and MIN_CONTEXT <= sel <= MAX_CONTEXT:
        est = estimate_memory(facts, sel, kv_type=KV_TYPE, gpu_layers=lim.gpu_layers)
        if est is not None:
            ctx_lines.append(_f(t, "dev.ctx.estimate", ram=fmt_bytes(est.ram_bytes, na), vram=fmt_bytes(est.vram_bytes, na)))
    ctx_lines.append(_f(t, "dev.ctx.stored", value=fmt_tokens(view.stored_override or None, na)))
    act = view.active
    ctx_lines.append(_f(t, "dev.ctx.active", n_ctx=fmt_tokens(act["n_ctx"], na), threads=act.get("threads") or na,
                        gpu=act.get("n_gpu_layers", 0)) if act else t("dev.ctx.active_none"))
    if lim.limiting_factor == "model":
        warnings.append(_f(t, "dev.ctx.limit_model", model=fmt_tokens(lim.model_max, na)))
    elif lim.limiting_factor == "memory":
        warnings.append(t("dev.ctx.limit_memory"))
    elif lim.limiting_factor == "unknown_model":
        warnings.append(t("dev.ctx.limit_unknown_model"))
    elif lim.limiting_factor == "not_estimable":
        warnings.append(t("dev.ctx.limit_not_estimable"))
    if lim.model_inspected and not lim.fits_minimum:
        warnings.append(t("dev.ctx.cant_fit"))
    if lim.model_inspected and not lim.memory_known:
        warnings.append(t("dev.ctx.ram_unknown"))
    if lim.model_inspected and lim.uncertain:
        warnings.append(t("dev.ctx.uncertain"))
    if view.notice and view.notice.startswith("selection_not_valid:"):
        _, pref, mx = view.notice.split(":")
        warnings.append(_f(t, "dev.ctx.notice_invalid", pref=pref, max=mx, default=DEFAULT_CONTEXT))
    presets = []
    for p in lim.presets:
        tip = ""
        if not p.enabled:
            tip = t("dev.ctx.preset_model" if p.reason == "model_limit" else "dev.ctx.preset_memory")
        elif p.risky:
            tip = t("dev.ctx.preset_risky")
        presets.append(PresetVM(p.tokens, p.label, lim.model_inspected, tip))
    can = view.enabled and lim.model_inspected
    hi = MAX_CONTEXT if can else MIN_CONTEXT
    slider_hi = max((p.tokens for p in lim.presets), default=MIN_CONTEXT) if can else MIN_CONTEXT
    return CardVM(tuple(model_lines), tuple(hw_lines), tuple(ctx_lines), tuple(presets), MIN_CONTEXT // 1000,
                  max(MIN_CONTEXT // 1000, slider_hi // 1000), MIN_CONTEXT, hi, max(MIN_CONTEXT, min(sel, hi)), can,
                  tuple(warnings))


def apply_message(result: ApplyResult, t: T) -> str:
    st, req = result.status, result.requested
    val = fmt_tokens(req, t("dev.ctx.na"))
    if st is ApplyStatus.APPLIED:
        parts = [_f(t, "dev.ctx.res.applied", value=val)]
        if result.confirmed_by_server is True:
            parts.append(_f(t, "dev.ctx.res.confirmed", reported=result.server_reported_ctx))
        elif result.confirmed_by_server is False:
            parts.append(_f(t, "dev.ctx.res.mismatch", reported=result.server_reported_ctx, value=val))
        else:
            parts.append(t("dev.ctx.res.unconfirmed"))
        return " ".join(parts)
    if st is ApplyStatus.DEVELOPER_DISABLED:
        return t("dev.ctx.res.disabled")
    if st is ApplyStatus.INVALID_VALUE:
        return _f(t, "dev.ctx.res.invalid", lo=MIN_CONTEXT, hi=MAX_CONTEXT)
    if st is ApplyStatus.EXCEEDS_LIMIT:
        return _f(t, "dev.ctx.res.exceeds", value=val, max=fmt_tokens(result.effective_max, "?"))
    if st is ApplyStatus.MODEL_UNAVAILABLE:
        return t("dev.ctx.res.unavailable")
    if st is ApplyStatus.BUSY:
        return t("dev.ctx.res.busy")
    kind = result.failure.kind.value if result.failure else "unknown"
    code = hex(result.failure.exit_code) if result.failure and result.failure.exit_code is not None else "?"
    reason = t(f"dev.ctx.res.fail.{kind}") if t(f"dev.ctx.res.fail.{kind}") != f"dev.ctx.res.fail.{kind}" \
        else t("dev.ctx.res.fail.unknown")
    reason = reason.format(value=val, code=code)
    prev = result.previous_working
    tail = (_f(t, "dev.ctx.res.rollback", value=val, prev=fmt_tokens(prev, "?")) if prev
            else _f(t, "dev.ctx.res.rollback_default", value=val))
    return f"{reason} {tail}"

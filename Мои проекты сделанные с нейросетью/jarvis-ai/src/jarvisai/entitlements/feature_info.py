"""Compatibility view of subscription feature metadata.

The authoritative implementation metadata lives in ``subscription.features``. Plan requirements
remain exclusively in ``entitlements.plans``. This module keeps the Stage 5.2 alternate public API
available without maintaining a duplicate feature catalogue.
"""
from __future__ import annotations

from dataclasses import dataclass

from jarvisai.subscription.features import FEATURE_META, GROUP_ORDER, Impl


@dataclass(frozen=True)
class FeatureInfo:
    group: str
    implemented: bool
    needs_hardware: bool = False


_GROUPS = {"core": "voice", "ui": "interface", "llm": "models"}
FEATURE_INFO: dict[str, FeatureInfo] = {
    item.feature_id: FeatureInfo(
        _GROUPS.get(item.group, item.group),
        item.impl is Impl.AVAILABLE,
        item.hardware,
    )
    for item in FEATURE_META
}
GROUPS: tuple[str, ...] = tuple(dict.fromkeys(_GROUPS.get(g, g) for g in GROUP_ORDER))


def info(feature_id: str) -> FeatureInfo | None:
    return FEATURE_INFO.get(feature_id)

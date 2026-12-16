"""Shared helpers for the Stage 6.4B tests (unittest only; no pytest features)."""
from __future__ import annotations

import shutil
import tempfile
import unittest
from pathlib import Path

from jarvisai.chat.code_recognition.models import CodeLanguage as L, SourceOrigin as O
from jarvisai.entitlements.service import EntitlementService
from jarvisai.execution import ExecutionConfig, ExecutionEngine, ExecutionRequest
from jarvisai.licensing.model import LicenseState, LicenseStatus
from jarvisai.licensing.tiers import Tier
from jarvisai.tools.catalog import default_catalog


class FixedPlan:
    """StatusSource for the REAL EntitlementService."""
    def __init__(self, plan: Tier = Tier.PRO) -> None:
        self.plan = plan

    def status(self) -> LicenseStatus:
        return LicenseStatus(LicenseState.FREE if self.plan is Tier.FREE else LicenseState.ACTIVE, self.plan)


def entitlements(plan: Tier = Tier.PRO) -> EntitlementService:
    return EntitlementService(default_catalog(), FixedPlan(plan))


class EngineCase(unittest.TestCase):
    plan = Tier.PRO

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="jarvis-exec-test-")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.base = self.tmp / "ws"
        self.engine = ExecutionEngine(entitlements(self.plan), ExecutionConfig(self.base))

    def request(self, code: str, language: L = L.PYTHON, *, origin: O = O.USER, message_id: str = "msg-1", **kw):
        return ExecutionRequest(code=code, language=language, message_id=message_id, origin=origin, **kw)

    def run_approved(self, code: str, language: L = L.PYTHON, **kw):
        req = self.request(code, language, **kw)
        return self.engine.execute(req, self.engine.approvals.issue(req))

    def need(self, language: L) -> None:
        if not self.engine.runtime_available(language):
            self.skipTest(f"{language.value} runtime is not installed in this environment")

    def leftovers(self) -> list[str]:
        return [p.name for p in self.base.iterdir()] if self.base.exists() else []

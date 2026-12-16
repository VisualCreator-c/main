import dataclasses
import unittest

from jarvisai.chat.code_recognition import analyze_message
from jarvisai.chat.code_recognition.models import (CodeLanguage as L, NEVER_EXECUTE_INTENTS, SourceOrigin as O,
                                                    UserIntent)
from jarvisai.execution import (ApprovalAuthority, ApprovalError, AuthorizationState, ErrorCode, ExecutionApproval,
                                ExecutionRequest)
from tests.exec_helpers import EngineCase


class AuthorizationTests(EngineCase):
    def test_user_code_without_approval_is_rejected(self):
        res = self.engine.execute(self.request("print(1)"), None)
        self.assertFalse(res.started)
        self.assertEqual(res.error.code, ErrorCode.NOT_AUTHORIZED)
        self.assertEqual(self.leftovers(), [])

    def test_user_code_with_matching_approval_is_accepted(self):
        res = self.run_approved("print('ok')")
        self.assertTrue(res.success)
        self.assertEqual(res.stdout.strip(), "ok")

    def test_ai_generated_code_always_requires_approval(self):
        req = self.request("print(1)", origin=O.AI_GENERATED)
        self.assertEqual(self.engine.execute(req, None).error.code, ErrorCode.NOT_AUTHORIZED)
        # the informational field cannot stand in for a real approval
        claimed = dataclasses.replace(req, authorization_state=AuthorizationState.APPROVED, request_id="x")
        self.assertEqual(self.engine.execute(claimed, None).error.code, ErrorCode.NOT_AUTHORIZED)
        self.assertTrue(self.engine.execute(req, self.engine.approvals.issue(req)).success)

    def test_there_is_no_automatic_execution_path(self):
        for origin in (O.USER, O.AI_GENERATED):
            for state in AuthorizationState:
                req = self.request("print(1)", origin=origin, authorization_state=state)
                self.assertFalse(self.engine.execute(req).started, (origin, state))

    def test_llm_style_boolean_is_not_an_approval(self):
        req = self.request("print(1)")
        for fake in (True, 1, "approved", {"approved": True}, object()):
            self.assertEqual(self.engine.execute(req, fake).error.code, ErrorCode.NOT_AUTHORIZED, fake)

    def test_forged_approval_is_rejected(self):
        req = self.request("print(1)")
        genuine = self.engine.approvals.issue(req)
        forged = dataclasses.replace(genuine, signature="0" * 64)
        self.assertEqual(self.engine.execute(req, forged).error.code, ErrorCode.NOT_AUTHORIZED)
        other_authority = ApprovalAuthority()
        foreign = other_authority.issue(req)                  # signed under a different secret
        self.assertEqual(self.engine.execute(req, foreign).error.code, ErrorCode.NOT_AUTHORIZED)
        extended = dataclasses.replace(genuine, expires_at=genuine.expires_at + 10_000)
        self.assertEqual(self.engine.execute(req, extended).error.code, ErrorCode.NOT_AUTHORIZED)
        self.assertEqual(self.leftovers(), [])

    def test_approval_for_another_message_is_rejected(self):
        req_a = self.request("print(1)", message_id="msg-A")
        req_b = self.request("print(1)", message_id="msg-B")
        approval = self.engine.approvals.issue(req_a)
        res = self.engine.execute(req_b, approval)
        self.assertEqual(res.error.code, ErrorCode.NOT_AUTHORIZED)
        self.assertIn("different", res.error.message)
        self.assertTrue(self.engine.execute(req_a, approval).success)    # still valid for its own request

    def test_approval_for_modified_code_is_rejected(self):
        req = self.request("print(1)")
        approval = self.engine.approvals.issue(req)
        for changed in ("print(2)", "print(1) ", "print(1)\n", "print( 1)"):
            res = self.engine.execute(dataclasses.replace(req, code=changed), approval)
            self.assertEqual(res.error.code, ErrorCode.NOT_AUTHORIZED, repr(changed))

    def test_approval_is_bound_to_language_origin_runtime_block_and_intent(self):
        req = self.request("print(1)", intent=UserIntent.EXECUTE_CODE, block_index=0)
        approval = self.engine.approvals.issue(req)
        variants = [dataclasses.replace(req, origin=O.AI_GENERATED), dataclasses.replace(req, block_index=1),
                    dataclasses.replace(req, intent=UserIntent.CODE_SUBMITTED),
                    dataclasses.replace(req, language=L.JAVASCRIPT, runtime=None)]
        for v in variants:
            res = self.engine.execute(v, approval)
            self.assertFalse(res.started, v)
            self.assertEqual(res.error.code, ErrorCode.NOT_AUTHORIZED, v)

    def test_approval_is_single_use(self):
        req = self.request("print(1)")
        approval = self.engine.approvals.issue(req)
        self.assertTrue(self.engine.execute(req, approval).success)
        replay = self.engine.execute(req, approval)
        self.assertFalse(replay.started)
        self.assertEqual(replay.error.code, ErrorCode.NOT_AUTHORIZED)
        self.assertIn("already used", replay.error.message)

    def test_approval_expires(self):
        now = [1000.0]
        authority = ApprovalAuthority(ttl_s=60, clock=lambda: now[0])
        engine = type(self.engine)(self.engine._ent, self.engine.config, approvals=authority)
        req = self.request("print(1)")
        approval = authority.issue(req)
        now[0] += 61
        res = engine.execute(req, approval)
        self.assertEqual(res.error.code, ErrorCode.NOT_AUTHORIZED)
        self.assertIn("expired", res.error.message)

    def test_rejected_attempts_do_not_burn_the_approval(self):
        req = self.request("print(1)", message_id="A")
        approval = self.engine.approvals.issue(req)
        wrong = self.request("print(1)", message_id="B")
        self.assertFalse(self.engine.execute(wrong, approval).started)
        self.assertTrue(self.engine.execute(req, approval).success)

    def test_explain_review_debug_and_ambiguous_intents_never_execute(self):
        blocked = [UserIntent.EXPLAIN_CODE, UserIntent.REVIEW_CODE, UserIntent.DEBUG_CODE, UserIntent.AMBIGUOUS,
                   UserIntent.ORDINARY_CHAT, UserIntent.GENERATE_CODE]
        self.assertEqual(set(blocked), set(NEVER_EXECUTE_INTENTS))
        for intent in blocked:
            req = self.request("print(1)", intent=intent)
            with self.assertRaises(ApprovalError) as ctx:                 # not even issuable
                self.engine.approvals.issue(req)
            self.assertEqual(ctx.exception.code, ErrorCode.INTENT_BLOCKED)
            for approval in (None, self.engine.approvals.issue(self.request("print(1)"))):
                res = self.engine.execute(req, approval)
                self.assertFalse(res.started, intent)
                self.assertEqual(res.error.code, ErrorCode.INTENT_BLOCKED, intent)

    def test_real_6_4a_analysis_drives_the_intent(self):
        msgs = {"Explain this code:\n```python\nprint(1)\n```": UserIntent.EXPLAIN_CODE,
                "Review this code:\n```python\nprint(1)\n```": UserIntent.REVIEW_CODE,
                "Find the bug in this:\n```python\nprint(1)\n```": UserIntent.DEBUG_CODE}
        for text, expected in msgs.items():
            analysis = analyze_message(text)
            self.assertEqual(analysis.intent, expected, text)
            block = analysis.code_blocks[0]
            req = ExecutionRequest.from_code_block(block, message_id="m", origin=analysis.origin, intent=analysis.intent)
            self.assertFalse(self.engine.execute(req, None).started)
            with self.assertRaises(ApprovalError):
                self.engine.approvals.issue(req)

    def test_runnable_6_4a_analysis_still_needs_confirmation(self):
        analysis = analyze_message("Run this:\n```python\nprint('hi')\n```")
        block = analysis.code_blocks[0]
        req = ExecutionRequest.from_code_block(block, message_id="m", origin=analysis.origin, intent=analysis.intent)
        self.assertEqual(self.engine.execute(req, None).error.code, ErrorCode.NOT_AUTHORIZED)
        res = self.engine.execute(req, self.engine.approvals.issue(req))
        self.assertTrue(res.success, res.error)
        self.assertEqual(res.stdout.strip(), "hi")

    def test_invalid_code_never_executes_even_when_approved(self):
        for lang, code in ((L.PYTHON, "print("), (L.JAVASCRIPT, "let = = 1;")):
            self.need(lang)
            res = self.run_approved(code, lang)
            self.assertFalse(res.started)
            self.assertEqual(res.error.code, ErrorCode.INVALID_SYNTAX)
            self.assertEqual(self.leftovers(), [])

    def test_unsupported_language_never_executes_even_when_approved(self):
        res = self.run_approved("echo hi", L.BASH)
        self.assertFalse(res.started)
        self.assertEqual(res.error.code, ErrorCode.UNSUPPORTED_LANGUAGE)

    def test_approval_object_is_not_forgeable_by_construction(self):
        req = self.request("print(1)")
        forged = ExecutionApproval("a", req.fingerprint, 0.0, 9e12, "sig", O.USER)
        self.assertEqual(self.engine.execute(req, forged).error.code, ErrorCode.NOT_AUTHORIZED)

    def test_mismatched_runtime_name_is_rejected(self):
        req = self.request("print(1)", runtime="node")
        res = self.engine.execute(req, self.engine.approvals.issue(req))
        self.assertEqual(res.error.code, ErrorCode.RUNTIME_INVALID)

    def test_request_validation(self):
        with self.assertRaises(ValueError):
            self.request("x", message_id=" ")
        with self.assertRaises(ValueError):
            self.request("x", timeout_s=0)
        with self.assertRaises(ValueError):
            self.request("x", output_limit=0)
        with self.assertRaises(TypeError):
            ExecutionRequest(code="x", language="python", message_id="m", origin=O.USER)


if __name__ == "__main__":
    unittest.main()

"""事故取证授权与结案证据链测试：按事故授权、撤回、版本与结案快照。

覆盖需求里的完整剧情：

1. 事故 I9 为日志 V40 开通受控共享；
2. 调查员送出取证申请后，值班员因日志内容更正撤回授权；
3. 第一次取证未返回即撤回，随后分别提交 I9 结案和 I10 对同一日志的新申请；
4. I10 不能继承 I9 的授权；
5. I9 能明确原取证申请是否已足以继续结案；
6. 同一结案不同时引用同一日志两个版本；
7. 已完成结案保留当时原证据的许可与版本。
"""
from __future__ import annotations

import unittest

from app.log_version import normalise_log
from app.seed import SEED_ROWS
from app.services import SERVICES
from app.services import evidence_grant as grants
from app.store import store


def reset_store() -> None:
    """把内存仓库恢复到种子状态，保证每个用例相互独立。"""
    store._tables = {name: [dict(row) for row in rows] for name, rows in SEED_ROWS.items()}
    store._tables["evidence_grant"] = []
    store._tables["evidence_request"] = []
    for row in store._tables["voyage_log"]:
        normalise_log(row)
    for row in store._tables["accident_log"]:
        row["事故编号"] = str(row.get("事故编号") or f"I{row.get('id', '')}")
        row.setdefault("结案证据摘要", "")
        row.setdefault("结案证据快照", [])


class EvidenceTestCase(unittest.TestCase):
    def setUp(self) -> None:
        reset_store()
        self.accident = SERVICES["accident_log"]
        self.log = SERVICES["voyage_log"]
        self.grant = SERVICES["evidence_grant"]
        self.request = SERVICES["evidence_request"]

    # -- 辅助 ---------------------------------------------------------------
    def authorize(self, accident_id: int, log_ref: str = "V40"):
        return self.accident.run_action(accident_id, "开通取证授权", {"日志编号": log_ref})

    def ask(self, accident_id: int, values: dict | None = None):
        return self.accident.run_action(accident_id, "提交取证申请", values or {"日志编号": "V40"})

    def revoke(self, accident_id: int, values: dict | None = None):
        return self.accident.run_action(accident_id, "撤回取证授权", values or {"日志编号": "V40"})

    def close(self, accident_id: int, values: dict | None = None):
        return self.accident.run_action(accident_id, "提交结案", values or {})

    def correct_log(self, note: str = "值班员核对后更正船位"):
        return self.log.run_action(
            40, "修正记录", {"更正原因": note, "船位经纬度": "31°21.5′N 121°49.0′E"}
        )


class TestScopedGrant(EvidenceTestCase):
    def test_grant_opens_controlled_sharing_only_for_that_accident(self):
        entry, message = self.authorize(9)
        self.assertIsNotNone(entry, message)
        log = self.log.get_entry(40)
        self.assertEqual(log["共享状态"], "受控共享")
        self.assertIn("I9", log["共享对象"])
        self.assertNotIn("I10", log["共享对象"])

        grant = store.rows("evidence_grant")[0]
        self.assertEqual(grant["事故编号"], "I9")
        self.assertEqual(grant["日志编号"], "V40")
        self.assertEqual(grant["日志版本"], 1)
        self.assertEqual(grant["status"], "授权中")

    def test_grant_requires_log_reference(self):
        entry, message = self.authorize(9, log_ref="")
        self.assertIsNone(entry)
        self.assertIn("日志编号", message)

    def test_draft_accident_cannot_authorize(self):
        entry, message = self.authorize(1, log_ref="V1")
        self.assertIsNone(entry)
        self.assertIn("草稿", message)

    def test_closed_accident_cannot_authorize(self):
        self.authorize(9)
        self.ask(9)
        self.request.run_action(1, "返回证据", {"证据内容": "航行数据"})
        self.close(9)
        entry, message = self.authorize(9)
        self.assertIsNone(entry)
        self.assertIn("已结案", message)


class TestRevokeOnCorrection(EvidenceTestCase):
    def test_correction_bumps_version_and_invalidates_grant_coverage(self):
        self.authorize(9)
        self.ask(9)
        request = store.rows("evidence_request")[0]
        self.assertEqual(request["日志版本"], 1)
        self.assertEqual(request["status"], "取证中")

        entry, message = self.correct_log()
        self.assertIsNotNone(entry, message)
        log = self.log.get_entry(40)
        self.assertEqual(log["版本号"], 2)
        self.assertEqual(len(log["版本历史"]), 1)
        self.assertNotEqual(log["内容指纹"], log["版本历史"][0]["内容指纹"])
        self.assertTrue(store.rows("evidence_grant")[0]["日志版本已变更"])

        # 原授权只覆盖 v1，不能凭它继续为新版本取证。
        entry, message = self.ask(9)
        self.assertIsNone(entry)
        self.assertIn("第 2 版", message)

    def test_revoke_aborts_pending_request(self):
        self.authorize(9)
        self.ask(9)
        _, message = self.revoke(9, {"日志编号": "V40", "撤回原因": "日志内容更正"})
        self.assertIn("中止", message)
        request = store.rows("evidence_request")[0]
        self.assertEqual(request["status"], "已中止")
        self.assertFalse(request["可用"])
        self.assertIn("日志内容更正", request["中止原因"])
        self.assertEqual(store.rows("evidence_grant")[0]["status"], "已撤回")
        self.assertEqual(self.log.get_entry(40)["共享状态"], "未共享")

    def test_aborted_request_cannot_return_evidence_later(self):
        self.authorize(9)
        self.ask(9)
        self.revoke(9)
        entry, message = self.request.run_action(1, "返回证据", {"证据内容": "迟到的证据"})
        self.assertIsNone(entry)
        self.assertIn("中止", message)
        self.assertEqual(store.rows("evidence_request")[0]["status"], "已中止")

    def test_new_request_after_revoke_is_rejected(self):
        self.authorize(9)
        self.ask(9)
        self.revoke(9)
        entry, message = self.ask(9)
        self.assertIsNone(entry)
        self.assertIn("有效授权", message)


class TestNoInheritance(EvidenceTestCase):
    def test_i10_cannot_use_i9_grant(self):
        self.authorize(9)
        entry, message = self.accident.run_action(
            10, "提交取证申请", {"授权单号": "EA-0001"}
        )
        self.assertIsNone(entry)
        self.assertIn("不能继承", message)

    def test_i10_needs_its_own_grant_for_same_log(self):
        self.authorize(9)
        self.ask(9)
        entry, message = self.authorize(10)
        self.assertIsNotNone(entry, message)
        grants_rows = store.rows("evidence_grant")
        self.assertEqual(len(grants_rows), 2)
        i10_grant = [row for row in grants_rows if row["事故编号"] == "I10"][0]
        self.assertEqual(i10_grant["status"], "授权中")

        entry, message = self.ask(10)
        self.assertIsNotNone(entry, message)
        i10_request = [
            row for row in store.rows("evidence_request") if row["事故编号"] == "I10"
        ][0]
        self.assertEqual(i10_request["授权单号"], i10_grant["授权单号"])

    def test_i9_revocation_does_not_touch_i10_grant(self):
        self.authorize(9)
        self.authorize(10)
        self.ask(10)
        self.revoke(9)
        i10_grant = [row for row in store.rows("evidence_grant") if row["事故编号"] == "I10"][0]
        self.assertEqual(i10_grant["status"], "授权中")
        i10_request = [row for row in store.rows("evidence_request") if row["事故编号"] == "I10"][0]
        self.assertEqual(i10_request["status"], "取证中")

    def test_i9_closure_cannot_consume_i10_evidence(self):
        self.revoke(9)  # 没有可撤回的授权
        self.authorize(10)
        self.ask(10)
        self.request.run_action(1, "返回证据", {"证据内容": "I10 的证据"})
        entry, message = self.close(9, {"证据申请": [1]})
        self.assertIsNone(entry)
        self.assertIn("未获事故授权", message)


class TestClosureSufficiency(EvidenceTestCase):
    def test_pending_request_is_not_sufficient(self):
        self.authorize(9)
        self.ask(9)
        chain = self.accident.evidence_chain(9)
        self.assertFalse(chain["original_request_sufficient"])
        self.assertFalse(chain["can_close"])
        self.assertIn("尚未返回", chain["message"])

        entry, message = self.close(9)
        self.assertIsNone(entry)
        self.assertIn("尚未返回", message)

    def test_original_request_sufficient_after_return(self):
        self.authorize(9)
        self.ask(9)
        entry, message = self.request.run_action(1, "返回证据", {"证据内容": "航行数据导出"})
        self.assertIsNotNone(entry, message)

        chain = self.accident.evidence_chain(9)
        self.assertTrue(chain["original_request_sufficient"])
        self.assertTrue(chain["can_close"])
        self.assertEqual(chain["selected_evidence"][0]["log_version"], 1)

    def test_unauthorized_log_cannot_enter_closure(self):
        self.authorize(9)
        self.ask(9)
        self.request.run_action(1, "返回证据", {"证据内容": "V40 证据"})
        # 未获 I9 授权的日志 V39，伪造一条已返回申请指向它。
        foreign = {
            "id": 999,
            "status": "已返回",
            "取证申请号": "ER-0999",
            "授权单号": "EA-9999",
            "授权记录编号": 9999,
            "事故编号": "I9",
            "事故记录编号": 9,
            "日志编号": "V39",
            "日志记录编号": 39,
            "日志版本": 1,
            "取证时授权状态": "授权中",
            "原始申请": False,
            "可用": True,
        }
        store.rows("evidence_request").append(foreign)
        entry, message = self.close(9, {"证据申请": [999]})
        self.assertIsNone(entry)
        self.assertIn("未获事故授权", message)


class TestRequestScope(EvidenceTestCase):
    def test_request_cannot_target_log_outside_grant(self):
        self.authorize(9)
        entry, message = self.accident.run_action(
            9, "提交取证申请", {"授权单号": "EA-0001", "日志编号": "V39"}
        )
        self.assertIsNone(entry)
        self.assertIn("只覆盖日志 V40", message)


class TestCreateContracts(EvidenceTestCase):
    def test_direct_request_creation_returns_entity(self):
        self.authorize(9)
        entry, missing = self.request.create_entry({"授权单号": "EA-0001", "日志编号": "V40"})
        self.assertIsNotNone(entry)
        self.assertEqual(missing, [])
        self.assertEqual(entry["日志编号"], "V40")

    def test_direct_request_creation_reports_domain_error(self):
        self.authorize(9)
        entry, message = self.request.create_entry({"授权单号": "EA-0001", "日志编号": "V39"})
        self.assertIsNone(entry)
        self.assertIsInstance(message, str)
        self.assertIn("只覆盖日志 V40", message)

    def test_grant_creation_reports_domain_error(self):
        entry, message = self.grant.create_entry({"事故编号": "I1", "日志编号": "V1"})
        self.assertIsNone(entry)
        self.assertIsInstance(message, str)
        self.assertIn("草稿", message)


class TestClosureSelection(EvidenceTestCase):
    def test_explicit_empty_selection_is_rejected(self):
        self.authorize(9)
        self.ask(9)
        self.request.run_action(1, "返回证据", {"证据内容": "v1 证据"})
        entry, message = self.close(9, {"证据申请": []})
        self.assertIsNone(entry)
        self.assertIn("至少选择", message)

    def test_selection_is_persisted_in_snapshot(self):
        self.authorize(9)
        self.ask(9)
        self.request.run_action(1, "返回证据", {"证据内容": "v1 证据"})
        entry, message = self.close(9, {"证据申请": [1]})
        self.assertIsNotNone(entry, message)
        self.assertEqual(store.rows("evidence_request")[0]["用于结案"], "I9")
        self.assertTrue(store.rows("evidence_grant")[0]["用于结案"])


class TestPostClosureCleanup(EvidenceTestCase):
    def test_unused_grant_is_revoked_after_closure(self):
        self.authorize(9, log_ref="V40")
        self.ask(9)
        self.request.run_action(1, "返回证据", {"证据内容": "v1 证据"})
        # I9 对第二条日志也授权，但结案只消费 V40 的证据。
        self.accident.run_action(9, "开通取证授权", {"日志编号": "V39"})
        self.assertIn("I9", self.log.get_entry(39)["共享对象"])

        entry, message = self.close(9)
        self.assertIsNotNone(entry, message)
        unused = [
            row for row in store.rows("evidence_grant")
            if row["日志编号"] == "V39"
        ][0]
        self.assertEqual(unused["status"], "已撤回")
        self.assertIn("已结案", unused["撤回原因"])
        self.assertEqual(self.log.get_entry(39)["共享状态"], "未共享")

        # 参与结案的授权也会停止共享，但快照仍保留取证时的许可与版本。
        used = [row for row in store.rows("evidence_grant") if row["日志编号"] == "V40"][0]
        self.assertEqual(used["status"], "已撤回")
        self.assertEqual(self.log.get_entry(40)["共享状态"], "未共享")
        snapshot = store.find("accident_log", 9)["结案证据快照"]
        self.assertEqual(snapshot[0]["取证时授权状态"], "授权中")
        self.assertEqual(snapshot[0]["日志版本"], 1)

    def test_evidence_cannot_be_returned_after_closure(self):
        self.authorize(9)
        self.ask(9)
        self.request.run_action(1, "返回证据", {"证据内容": "v1 证据"})
        self.close(9)

        self.accident.run_action(10, "开通取证授权", {"日志编号": "V40"})
        self.ask(10)
        self.accident.run_action(10, "确认事故")
        self.close(10)
        # 结案后回到 I9 再次申请取证会被事故状态拦截。
        entry, message = self.ask(9)
        self.assertIsNone(entry)


class TestVersionConflicts(EvidenceTestCase):
    def _produce_two_versions(self) -> None:
        self.authorize(9)
        self.ask(9)
        self.request.run_action(1, "返回证据", {"证据内容": "v1 证据"})
        self.correct_log()
        self.revoke(9, {"日志编号": "V40", "撤回原因": "日志更正后重新取证"})
        self.authorize(9)
        self.ask(9)
        self.request.run_action(2, "返回证据", {"证据内容": "v2 证据"})

    def test_same_closure_cannot_cite_two_versions_of_one_log(self):
        self._produce_two_versions()
        entry, message = self.close(9, {"证据申请": [1, 2]})
        self.assertIsNone(entry)
        self.assertIn("两个版本", message)

    def test_default_closure_uses_original_version_only(self):
        self._produce_two_versions()
        entry, message = self.close(9)
        self.assertIsNotNone(entry, message)
        snapshot = store.find("accident_log", 9)["结案证据快照"]
        self.assertEqual(len(snapshot), 1)
        self.assertEqual(snapshot[0]["日志编号"], "V40")
        self.assertEqual(snapshot[0]["日志版本"], 1)


class TestClosedSnapshot(EvidenceTestCase):
    def test_closed_case_keeps_original_permission_and_version(self):
        self.authorize(9)
        self.ask(9)
        self.request.run_action(1, "返回证据", {"证据内容": "v1 证据"})
        self.correct_log()
        # 日志更正后授权被撤回，但已经返回的原版本证据仍按当时的许可结案。
        self.revoke(9, {"日志编号": "V40", "撤回原因": "日志内容更正"})

        entry, message = self.close(9)
        self.assertIsNotNone(entry, message)
        accident = store.find("accident_log", 9)
        self.assertEqual(accident["status"], "已结案")
        snapshot = accident["结案证据快照"]
        self.assertEqual(len(snapshot), 1)
        self.assertEqual(snapshot[0]["日志编号"], "V40")
        self.assertEqual(snapshot[0]["日志版本"], 1)
        self.assertEqual(snapshot[0]["取证时授权状态"], "授权中")

        # 结案后快照不可再被修改，也不会因后续授权/日志变化而改变。
        entry, message = self.close(9, {"证据申请": [1]})
        self.assertIsNotNone(entry)
        self.assertIn("保留", message)
        chain = self.accident.evidence_chain(9)
        self.assertTrue(chain["closed"])
        self.assertEqual(chain["closure_snapshot"], snapshot)

    def test_closed_case_rejects_further_evidence_actions(self):
        self.authorize(9)
        self.ask(9)
        self.request.run_action(1, "返回证据", {"证据内容": "v1 证据"})
        self.close(9)
        entry, message = self.accident.run_action(9, "补充证据")
        self.assertIsNone(entry)
        self.assertIn("不可修改", message)
        entry, message = self.ask(9)
        self.assertIsNone(entry)


class TestGrantServiceDirectly(EvidenceTestCase):
    def test_revoke_through_grant_service_aborts_requests(self):
        self.authorize(9)
        self.ask(9)
        entry, message = self.grant.run_action(1, "撤回授权", {"撤回原因": "调查结束"})
        self.assertIsNotNone(entry, message)
        self.assertEqual(store.rows("evidence_request")[0]["status"], "已中止")
        items, _ = self.grant.list_requests(1)
        self.assertEqual(items[0]["status"], "已中止")

    def test_revoke_twice_rejected(self):
        self.authorize(9)
        self.revoke(9)
        entry, message = self.revoke(9, {"授权单号": "EA-0001"})
        self.assertIsNone(entry)
        self.assertIn("已撤回", message)

    def test_request_service_lists_status_explanation(self):
        self.authorize(9)
        self.ask(9)
        items, _ = self.request.list_entries()
        self.assertEqual(items[0]["状态说明"], "等待授权范围内取证")


class TestSourceClassification(EvidenceTestCase):
    def test_fingerprint_changes_after_correction(self):
        before = grants.resolve_log("V40")["内容指纹"]
        self.correct_log()
        after = grants.resolve_log("V40")["内容指纹"]
        self.assertNotEqual(before, after)
        self.assertEqual(len(grants.resolve_log("V40")["版本历史"]), 1)


if __name__ == "__main__":
    unittest.main()

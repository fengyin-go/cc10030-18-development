"""事故记录领域服务：支持按事故限定航海日志的取证授权，并按原日志证据结案。

结案不再只是状态流转：必须消费事故证据授权单覆盖的原日志证据，
未获本事故授权的日志、尚未返回或已中止的取证申请都不能计入结案。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services import evidence_grant as grants


class AccidentLogService(BaseModuleService):
    MODULE = "accident_log"
    ENTITY = "事故记录"
    OPERATION_TERM = "确认事故"
    LIST_FIELDS = [
        "事故编号", "发生时间", "发生海域", "涉事船舶", "事故等级",
        "人员伤亡", "污染情况", "上报时间", "结案证据摘要", "备注说明",
    ]
    REQUIRED_FIELDS = ["发生时间", "发生海域", "涉事船舶"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已结案"]
    ACTION_RULES = {
        "确认事故": "已确认",
        "补充证据": "待确认",
        "提交结案": "已结案",
        # 状态流转仍由本服务裁决，授权/取证只是结案证据链的前置条件。
        "开通取证授权": "已确认",
        "撤回取证授权": "已确认",
        "提交取证申请": "已确认",
    }
    NEGATIVE_ACTIONS = []

    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str] | str]:
        entry, missing = super().create_entry(values)
        if entry is None:
            return None, missing
        entry["事故编号"] = str(entry.get("事故编号") or f"I{entry['id']}")
        # 结案证据摘要由结案动作写入，登记时忽略前端传值。
        entry["结案证据摘要"] = ""
        entry["结案证据快照"] = []
        return entry, []

    def list_entries(self, **kwargs: Any) -> tuple[list[dict[str, Any]], int]:
        items, total = super().list_entries(**kwargs)
        for item in items:
            item.setdefault("事故编号", grants.accident_code(item))
            item.setdefault("结案证据摘要", "")
        return items, total

    # -- 动作分派 -----------------------------------------------------------
    def run_action(
        self,
        entry_id: int,
        action: str,
        values: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        values = values or {}
        if action == "开通取证授权":
            return self.authorize_evidence(entry_id, values)
        if action in ("撤回取证授权", "撤销取证授权"):
            return self.revoke_evidence(entry_id, values)
        if action == "提交取证申请":
            return self.request_evidence(entry_id, values)
        if action == "提交结案":
            return self.submit_closure(entry_id, values)
        if action == "补充证据":
            entry = self.get_entry(entry_id)
            if entry is not None and entry.get("status") == "已结案":
                return None, "事故已结案，结案证据快照不可修改"
        return super().run_action(entry_id, action)

    # -- 授权 ---------------------------------------------------------------
    def _resolve_log_ref(self, entry: dict[str, Any], values: dict[str, Any]) -> Any:
        return values.get("日志编号") or values.get("日志记录编号") or entry.get("日志编号")

    def authorize_evidence(
        self,
        entry_id: int,
        values: dict[str, Any],
    ) -> tuple[dict[str, Any] | None, str]:
        entry = self.get_entry(entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        if entry.get("status") not in ("待确认", "已确认"):
            return None, (
                f"事故 {grants.accident_code(entry)} 当前状态为「{entry.get('status')}」，"
                "不能办理取证授权"
            )
        log_ref = self._resolve_log_ref(entry, values)
        if log_ref in (None, ""):
            return None, "开通取证授权必须指定日志编号（如 V40）"

        grant, missing = grants.EvidenceGrantService().create_entry({
            "事故编号": grants.accident_code(entry),
            "日志编号": log_ref,
            "授权用途": values.get("授权用途") or "事故取证",
            "授权人": values.get("授权人") or "值班员",
            "备注说明": values.get("备注说明") or values.get("remark") or "",
        })
        if grant is None:
            if isinstance(missing, list):
                return None, f"缺少必填字段：{'、'.join(missing)}"
            return None, str(missing)

        log = grants.resolve_log(log_ref)
        log_code = grants.log_code(log)
        return entry, (
            f"已为事故 {grants.accident_code(entry)} 开通日志 {log_code} 受控共享，"
            f"授权单 {grant.get('授权单号')} 覆盖第 {grant.get('日志版本')} 版"
        )

    def revoke_evidence(
        self,
        entry_id: int,
        values: dict[str, Any],
    ) -> tuple[dict[str, Any] | None, str]:
        entry = self.get_entry(entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"

        grant = None
        grant_ref = values.get("授权单号") or values.get("授权记录编号") or values.get("grant_id")
        if grant_ref not in (None, ""):
            if str(grant_ref).isdigit():
                grant = grants.EvidenceGrantService().get_entry(int(grant_ref))
            if grant is None:
                for row in grants.store.rows(grants.GRANT_MODULE):
                    if str(row.get("授权单号", "")) == str(grant_ref):
                        grant = row
                        break
        else:
            log_ref = self._resolve_log_ref(entry, values)
            if log_ref not in (None, ""):
                log = grants.resolve_log(log_ref)
                if log is not None:
                    grant = grants.active_grant(int(entry["id"]), int(log["id"]))
            if grant is None:
                active = [
                    row for row in grants.grants_for_accident(int(entry["id"]))
                    if row.get("status") == grants.ACTIVE
                ]
                if len(active) == 1:
                    grant = active[0]

        if grant is None:
            return None, "事故没有可撤回的取证授权，请指定授权单号"
        if int(grant.get("事故记录编号", 0)) != int(entry["id"]):
            return None, (
                f"授权单 {grant.get('授权单号')} 属于事故 {grant.get('事故编号')}，"
                f"不能用于事故 {grants.accident_code(entry)}"
            )

        grant, message = grants.EvidenceGrantService().revoke_grant(
            int(grant["id"]),
            reason=str(values.get("撤回原因") or values.get("remark") or ""),
            operator=str(values.get("撤回人") or values.get("授权人") or "值班员"),
        )
        if grant is None:
            return None, message
        return entry, message

    def request_evidence(
        self,
        entry_id: int,
        values: dict[str, Any],
    ) -> tuple[dict[str, Any] | None, str]:
        entry = self.get_entry(entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"

        grant = None
        grant_ref = values.get("授权单号") or values.get("授权记录编号") or values.get("grant_id")
        if grant_ref not in (None, ""):
            if str(grant_ref).isdigit():
                grant = grants.EvidenceGrantService().get_entry(int(grant_ref))
            if grant is None:
                for row in grants.store.rows(grants.GRANT_MODULE):
                    if str(row.get("授权单号", "")) == str(grant_ref):
                        grant = row
                        break
        else:
            log_ref = self._resolve_log_ref(entry, values)
            if log_ref not in (None, ""):
                log = grants.resolve_log(log_ref)
                if log is not None:
                    grant = grants.active_grant(int(entry["id"]), int(log["id"]))

        if grant is None:
            return None, (
                f"事故 {grants.accident_code(entry)} 没有覆盖该日志的有效授权单，"
                "不能提交取证申请"
            )
        if int(grant.get("事故记录编号", 0)) != int(entry["id"]):
            return None, (
                f"授权单 {grant.get('授权单号')} 属于事故 {grant.get('事故编号')}，"
                f"事故 {grants.accident_code(entry)} 不能继承使用"
            )

        request, message = grants.EvidenceGrantService().submit_evidence_request(
            int(grant["id"]),
            requester=str(values.get("申请人") or "事故调查员"),
            note=str(values.get("申请说明") or values.get("备注说明") or ""),
            accident_ref=entry["id"],
            log_ref=values.get("日志编号"),
        )
        if request is None:
            return None, message
        return entry, message

    # -- 结案 ---------------------------------------------------------------
    def submit_closure(
        self,
        entry_id: int,
        values: dict[str, Any],
    ) -> tuple[dict[str, Any] | None, str]:
        keys = ("证据申请", "证据申请编号", "evidence_request_ids")
        explicit = any(key in values for key in keys)
        raw_ids = next((values[key] for key in keys if key in values), None)
        evidence_request_ids = None
        if explicit:
            if raw_ids in (None, "") or raw_ids == []:
                raw_ids = []
            if isinstance(raw_ids, str):
                raw_ids = [part for part in raw_ids.replace("，", ",").split(",") if part.strip()]
            try:
                evidence_request_ids = [int(item) for item in raw_ids]
            except (TypeError, ValueError):
                return None, "证据申请编号必须是数字列表或用逗号分隔的编号"
            if not evidence_request_ids:
                return None, "提交结案必须至少选择一份已返回的原日志证据"

        accident, message = grants.close_accident(
            entry_id,
            evidence_request_ids=evidence_request_ids,
            operator=str(values.get("结案人") or "事故调查员"),
        )
        return accident, message

    # -- 查询辅助 -----------------------------------------------------------
    def evidence_chain(self, entry_id: int) -> dict[str, Any]:
        return grants.closure_assessment(entry_id)

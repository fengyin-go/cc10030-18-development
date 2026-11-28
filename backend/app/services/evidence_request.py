"""取证申请领域服务：调查员凭事故证据授权单提出的日志取证申请。

一条申请在提交时锁定航海日志的版本与内容指纹；只有授权仍有效且
申请状态为「已返回」时，才能作为事故结案的证据。
"""
from __future__ import annotations

from typing import Any

from app.services import evidence_grant as grants
from app.services.base import BaseModuleService
from app.store import store


class EvidenceRequestService(BaseModuleService):
    MODULE = grants.REQUEST_MODULE
    ENTITY = "取证申请"
    OPERATION_TERM = "返回证据"
    LIST_FIELDS = [
        "取证申请号", "授权单号", "事故编号", "日志编号", "日志版本",
        "状态说明", "申请人", "申请时间", "返回时间", "经办人", "备注说明",
    ]
    REQUIRED_FIELDS = ["授权单号", "日志编号"]
    STATUS_ORDER = [grants.REQUEST_PENDING, grants.REQUEST_RETURNED, grants.REQUEST_ABORTED]
    ACTION_RULES = {}
    NEGATIVE_ACTIONS = []

    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str] | str]:
        grant_ref = values.get("授权单号")
        grant = grants.EvidenceGrantService().get_entry(int(grant_ref)) if str(grant_ref or "").isdigit() else None
        if grant is None:
            for row in store.rows(grants.GRANT_MODULE):
                if str(row.get("授权单号", "")) == str(grant_ref):
                    grant = row
                    break
        if grant is None:
            if not str(grant_ref or "").strip():
                return None, "缺少必填字段：授权单号"
            return None, f"事故证据授权单 {grant_ref} 不存在"
        request, message = grants.EvidenceGrantService().submit_evidence_request(
            int(grant["id"]),
            requester=str(values.get("申请人") or "事故调查员"),
            note=str(values.get("备注说明") or ""),
            accident_ref=values.get("事故编号"),
            log_ref=values.get("日志编号"),
        )
        if request is None:
            return None, message
        return request, []

    def list_entries(self, **kwargs: Any) -> tuple[list[dict[str, Any]], int]:
        items, total = super().list_entries(**kwargs)
        for item in items:
            if item.get("status") == grants.REQUEST_ABORTED:
                item["状态说明"] = item.get("中止原因", "") or "授权撤回，申请中止"
            elif item.get("status") == grants.REQUEST_RETURNED:
                item["状态说明"] = "已返回，可作为结案原日志证据"
            else:
                item["状态说明"] = "等待授权范围内取证"
            item.setdefault("日志版本", 1)
        return items, total

    def run_action(
        self,
        entry_id: int,
        action: str,
        values: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        values = values or {}
        remark = str(values.get("证据内容") or values.get("remark") or "")
        if action in ("返回证据", "提交证据"):
            return grants.EvidenceGrantService().return_evidence(
                entry_id,
                remark,
                operator=str(values.get("经办人") or "事故调查员"),
            )
        if action in ("中止申请", "撤回申请"):
            request = self.get_entry(entry_id)
            if request is None:
                return None, f"取证申请 {entry_id} 不存在"
            if request.get("status") != grants.REQUEST_PENDING:
                return None, f"取证申请 {request.get('取证申请号')} 状态为「{request.get('status')}」，不能中止"
            request["status"] = grants.REQUEST_ABORTED
            request["pending"] = False
            request["可用"] = False
            request["中止时间"] = grants.now_text()
            request["中止原因"] = remark or "申请人主动中止"
            return request, f"取证申请 {request.get('取证申请号')} 已中止"
        return None, f"动作「{action}」不属于{self.MODULE}可执行范围"

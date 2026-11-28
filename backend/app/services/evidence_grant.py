"""事故证据授权单领域服务：按事故限定航海日志的受控共享。

业务边界：

* 一条航海日志可以对多个事故分别开通共享，但每张授权单只属于一个事故；
  事故之间不继承授权（I10 不能复用 I9 的授权单）。
* 授权单记录签发时的日志版本与内容指纹。日志内容更正后版本递增，
  原授权只覆盖原版本，必须撤回后重新签发才能继续取证。
* 取证申请在提交时固定日志版本与指纹；只有「已返回」的申请可以作为
  结案证据。授权撤回时，尚未返回的申请立即中止，不能事后返回。
* 结案只消费事故证据授权单覆盖的原日志；同一结案每个日志只能选一个
  版本；结案时写入不可变快照，保留取证时的许可状态与日志版本。
"""
from __future__ import annotations

import copy
from datetime import datetime
from typing import Any

from app.services.base import BaseModuleService
from app.store import store

GRANT_MODULE = "evidence_grant"
REQUEST_MODULE = "evidence_request"

ACTIVE = "授权中"
REVOKED = "已撤回"
REQUEST_PENDING = "取证中"
REQUEST_RETURNED = "已返回"
REQUEST_ABORTED = "已中止"


def now_text() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


# ---------------------------------------------------------------------------
# 业务对象解析：接口既接受数据库 id，也接受业务编号（I9 / V40）。
# ---------------------------------------------------------------------------

def accident_code(row: dict[str, Any] | None) -> str:
    if not row:
        return ""
    return str(row.get("事故编号") or f"I{row.get('id', '')}")


def log_code(row: dict[str, Any] | None) -> str:
    if not row:
        return ""
    return str(row.get("日志编号") or f"V{row.get('id', '')}")


def _lookup(module: str, ref: Any, code_field: str, fallback_prefix: str) -> dict[str, Any] | None:
    if ref is None or str(ref).strip() == "":
        return None
    text = str(ref).strip()
    if text.isdigit():
        found = store.find(module, int(text))
        if found is not None:
            return found
    for row in store.rows(module):
        code = str(row.get(code_field) or f"{fallback_prefix}{row.get('id', '')}")
        if code == text:
            return row
    return None


def resolve_accident(ref: Any) -> dict[str, Any] | None:
    return _lookup("accident_log", ref, "事故编号", "I")


def resolve_log(ref: Any) -> dict[str, Any] | None:
    return _lookup("voyage_log", ref, "日志编号", "V")


def _next_id(rows: list[dict[str, Any]]) -> int:
    return max((int(row.get("id", 0)) for row in rows), default=0) + 1


def requests_for_grant(grant_id: int) -> list[dict[str, Any]]:
    return sorted(
        (
            row for row in store.rows(REQUEST_MODULE)
            if int(row.get("授权记录编号", 0)) == int(grant_id)
        ),
        key=lambda row: int(row.get("id", 0)),
    )


def grants_for_accident(accident_id: int) -> list[dict[str, Any]]:
    return sorted(
        (
            row for row in store.rows(GRANT_MODULE)
            if int(row.get("事故记录编号", 0)) == int(accident_id)
        ),
        key=lambda row: int(row.get("id", 0)),
    )


def requests_for_accident(accident_id: int) -> list[dict[str, Any]]:
    return sorted(
        (
            row for row in store.rows(REQUEST_MODULE)
            if int(row.get("事故记录编号", 0)) == int(accident_id)
        ),
        key=lambda row: int(row.get("id", 0)),
    )


def active_grant(accident_id: int, log_id: int) -> dict[str, Any] | None:
    for grant in grants_for_accident(accident_id):
        if int(grant.get("日志记录编号", 0)) == int(log_id) and grant.get("status") == ACTIVE:
            return grant
    return None


def refresh_log_sharing(log_id: int | str) -> None:
    """把授权单状态投影到航海日志的「受控共享」展示字段。"""
    log = resolve_log(log_id)
    if log is None:
        return
    grants = [
        grant for grant in store.rows(GRANT_MODULE)
        if int(grant.get("日志记录编号", 0)) == int(log.get("id", 0))
        and grant.get("status") == ACTIVE
    ]
    grants.sort(key=lambda row: int(row.get("id", 0)))
    if grants:
        log["共享状态"] = "受控共享"
        log["共享对象"] = "、".join(
            f"{grant.get('事故编号', '')}（v{grant.get('日志版本', '')}）" for grant in grants
        )
    else:
        log["共享状态"] = "未共享"
        log["共享对象"] = ""


def mark_grants_after_log_change(log_id: int | str, new_version: int) -> None:
    """日志内容更正后，标记覆盖旧版本的授权单，提示值班员复核/撤回。"""
    log = resolve_log(log_id)
    if log is None:
        return
    for grant in store.rows(GRANT_MODULE):
        if int(grant.get("日志记录编号", 0)) != int(log.get("id", 0)):
            continue
        if int(grant.get("日志版本", 0)) != int(new_version):
            grant["日志版本已变更"] = True


class EvidenceGrantService(BaseModuleService):
    MODULE = GRANT_MODULE
    ENTITY = "事故证据授权单"
    OPERATION_TERM = "撤回授权"
    LIST_FIELDS = [
        "授权单号", "事故编号", "日志编号", "日志版本", "授权用途",
        "授权人", "授权时间", "撤回原因", "备注说明",
    ]
    REQUIRED_FIELDS = ["事故编号", "日志编号"]
    STATUS_ORDER = [ACTIVE, REVOKED]
    ACTION_RULES = {"撤回授权": REVOKED, "撤销授权": REVOKED}
    NEGATIVE_ACTIONS = []

    # -- 登记授权单 ---------------------------------------------------------
    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str] | str]:
        missing = [
            field for field in self.REQUIRED_FIELDS
            if not str(values.get(field) or "").strip()
        ]
        if missing:
            return None, missing

        accident = resolve_accident(values.get("事故编号"))
        if accident is None:
            return None, f"事故 {values.get('事故编号')} 不存在，不能开通受控共享"
        log = resolve_log(values.get("日志编号"))
        if log is None:
            return None, f"航海日志 {values.get('日志编号')} 不存在，不能开通受控共享"
        if accident.get("status") == "已结案":
            return None, f"事故 {accident_code(accident)} 已结案，不能再新增取证授权"
        if accident.get("status") == "草稿":
            return None, f"事故 {accident_code(accident)} 还是草稿，确认后才能办理取证授权"

        if active_grant(int(accident["id"]), int(log["id"])) is not None:
            return None, (
                f"事故 {accident_code(accident)} 已持有日志 {log_code(log)} 的有效授权，"
                "无需重复开通"
            )

        rows = store.rows(self.MODULE)
        entry_id = _next_id(rows)
        version = int(log.get("版本号", 1) or 1)
        entry: dict[str, Any] = {
            "id": entry_id,
            "status": ACTIVE,
            "pending": False,
            "abnormal": False,
        }
        for field in self.LIST_FIELDS:
            entry[field] = values.get(field, "")
        entry.update({
            "授权单号": str(values.get("授权单号") or f"EA-{entry_id:04d}"),
            "事故编号": accident_code(accident),
            "事故记录编号": int(accident["id"]),
            "日志编号": log_code(log),
            "日志记录编号": int(log["id"]),
            "日志版本": version,
            "内容指纹": str(log.get("内容指纹", "")),
            "授权用途": str(values.get("授权用途") or "事故取证"),
            "授权人": str(values.get("授权人") or "值班员"),
            "授权时间": str(values.get("授权时间") or now_text()),
            "备注说明": str(values.get("备注说明") or ""),
            "撤回时间": "",
            "撤回原因": "",
            "撤回人": "",
            "日志版本已变更": False,
            "用于结案": False,
        })
        rows.append(entry)
        refresh_log_sharing(int(log["id"]))
        return entry, []

    # -- 通用动作 -----------------------------------------------------------
    def run_action(
        self,
        entry_id: int,
        action: str,
        values: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        values = values or {}
        if action in ("撤回授权", "撤销授权"):
            return self.revoke_grant(
                entry_id,
                reason=str(values.get("撤回原因") or values.get("remark") or ""),
                operator=str(values.get("撤回人") or "值班员"),
            )
        if action in ("签发授权", "恢复授权"):
            grant = self.get_entry(entry_id)
            if grant is None:
                return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
            if grant.get("status") == ACTIVE:
                return grant, f"授权单 {grant.get('授权单号')} 已处于授权中"
            return None, "已撤回的授权单不能直接恢复，请重新登记取证授权单"
        return None, f"动作「{action}」不属于{self.MODULE}可执行范围"

    # -- 撤回授权 -----------------------------------------------------------
    def revoke_grant(
        self,
        grant_id: int,
        reason: str = "",
        operator: str = "值班员",
    ) -> tuple[dict[str, Any] | None, str]:
        grant = self.get_entry(grant_id)
        if grant is None:
            return None, f"{self.ENTITY} {grant_id} 不存在或已归档"
        if grant.get("status") != ACTIVE:
            return None, f"授权单 {grant.get('授权单号')} 当前状态为「{grant.get('status')}」，不能撤回"

        reason = (reason or "").strip()
        if not reason:
            reason = "未填写撤回原因"
        grant["status"] = REVOKED
        grant["pending"] = False
        grant["撤回时间"] = now_text()
        grant["撤回原因"] = reason
        grant["撤回人"] = operator

        aborted = 0
        for request in requests_for_grant(grant_id):
            if request.get("status") != REQUEST_PENDING:
                continue
            request["status"] = REQUEST_ABORTED
            request["pending"] = False
            request["可用"] = False
            request["中止时间"] = grant["撤回时间"]
            request["中止原因"] = f"授权已撤回：{reason}"
            aborted += 1

        refresh_log_sharing(grant.get("日志记录编号", 0))
        message = f"授权单 {grant.get('授权单号')} 已撤回"
        if aborted:
            message += f"，{aborted} 条尚未返回的取证申请已中止，不能用于结案"
        return grant, message

    # -- 取证申请 -----------------------------------------------------------
    def submit_evidence_request(
        self,
        grant_id: int,
        requester: str = "事故调查员",
        note: str = "",
        accident_ref: Any | None = None,
        log_ref: Any | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        grant = self.get_entry(grant_id)
        if grant is None:
            return None, f"{self.ENTITY} {grant_id} 不存在或已归档"

        if log_ref not in (None, ""):
            log = resolve_log(log_ref)
            if log is None:
                return None, f"航海日志 {log_ref} 不存在"
            if int(log["id"]) != int(grant.get("日志记录编号", 0)):
                return None, (
                    f"授权单 {grant.get('授权单号')} 只覆盖日志 {grant.get('日志编号')}，"
                    f"不能用于日志 {log_code(log)}"
                )

        if accident_ref is not None:
            accident = resolve_accident(accident_ref)
            if accident is None:
                return None, f"事故 {accident_ref} 不存在"
            if int(accident["id"]) != int(grant.get("事故记录编号", 0)):
                return None, (
                    f"授权单 {grant.get('授权单号')} 属于事故 {grant.get('事故编号')}，"
                    f"不能用于事故 {accident_code(accident)}；事故之间不继承取证授权"
                )

        if grant.get("status") != ACTIVE:
            return None, f"授权单 {grant.get('授权单号')} 已撤回，不能提交新的取证申请"

        accident = store.find("accident_log", int(grant.get("事故记录编号", 0)))
        if accident is not None and accident.get("status") == "已结案":
            return None, f"事故 {grant.get('事故编号')} 已结案，不能再提交取证申请"

        log = resolve_log(grant.get("日志记录编号"))
        if log is None:
            return None, f"航海日志 {grant.get('日志编号')} 不存在"
        current_version = int(log.get("版本号", 1) or 1)
        granted_version = int(grant.get("日志版本", 1) or 1)
        current_fingerprint = str(log.get("内容指纹", ""))
        if current_version != granted_version or (
            grant.get("内容指纹") and current_fingerprint
            and current_fingerprint != str(grant.get("内容指纹"))
        ):
            grant["日志版本已变更"] = True
            return None, (
                f"航海日志 {grant.get('日志编号')} 已更正为第 {current_version} 版，"
                f"授权单 {grant.get('授权单号')} 只覆盖原日志第 {granted_version} 版；"
                "请撤回原授权后按新版本重新签发"
            )

        rows = store.rows(REQUEST_MODULE)
        request_id = _next_id(rows)
        existing = requests_for_grant(grant_id)
        request: dict[str, Any] = {
            "id": request_id,
            "status": REQUEST_PENDING,
            "pending": True,
            "abnormal": False,
            "取证申请号": f"ER-{request_id:04d}",
            "授权单号": grant.get("授权单号", ""),
            "授权记录编号": int(grant["id"]),
            "事故编号": grant.get("事故编号", ""),
            "事故记录编号": int(grant.get("事故记录编号", 0)),
            "日志编号": grant.get("日志编号", ""),
            "日志记录编号": int(grant.get("日志记录编号", 0)),
            "日志版本": int(grant.get("日志版本", 1)),
            "内容指纹": str(grant.get("内容指纹", "")),
            "取证用途": str(grant.get("授权用途", "事故取证")),
            "申请人": requester or "事故调查员",
            "申请时间": now_text(),
            "申请说明": note or "",
            "返回时间": "",
            "证据内容": "",
            "经办人": "",
            # 取证时的许可快照：后续撤回不改变这里，结案快照会原样保留。
            "取证时授权状态": ACTIVE,
            "原始申请": len(existing) == 0,
            "可用": False,
            "中止时间": "",
            "中止原因": "",
            "日志已更正": False,
            "用于结案": "",
        }
        rows.append(request)
        return request, (
            f"取证申请 {request['取证申请号']} 已提交，"
            f"锁定日志 {request['日志编号']} 第 {request['日志版本']} 版"
        )

    # -- 证据返回 -----------------------------------------------------------
    def return_evidence(
        self,
        request_id: int,
        content: str,
        operator: str = "事故调查员",
    ) -> tuple[dict[str, Any] | None, str]:
        request = store.find(REQUEST_MODULE, request_id)
        if request is None:
            return None, f"取证申请 {request_id} 不存在"
        if request.get("status") == REQUEST_ABORTED:
            return None, f"取证申请 {request.get('取证申请号')} 已因授权撤回而中止，不能补交证据"
        if request.get("status") == REQUEST_RETURNED:
            return None, f"取证申请 {request.get('取证申请号')} 已返回，不能重复提交"
        if request.get("status") != REQUEST_PENDING:
            return None, f"取证申请 {request.get('取证申请号')} 状态为「{request.get('status')}」，不能返回证据"

        grant = store.find(GRANT_MODULE, int(request.get("授权记录编号", 0)))
        if grant is None:
            return None, "取证申请关联的授权单不存在"
        accident = store.find("accident_log", int(request.get("事故记录编号", 0)))
        if accident is not None and accident.get("status") == "已结案":
            return None, f"事故 {accident_code(accident)} 已结案，不能再返回证据"
        if grant.get("status") != ACTIVE:
            request["status"] = REQUEST_ABORTED
            request["pending"] = False
            request["可用"] = False
            request["中止时间"] = now_text()
            request["中止原因"] = "授权已撤回，取证申请不能返回"
            return None, f"授权单 {grant.get('授权单号')} 已撤回，本次取证申请不能返回"

        if not str(content or "").strip():
            return None, "证据内容不能为空"

        log = resolve_log(request.get("日志记录编号"))
        if log is not None and int(log.get("版本号", 1) or 1) != int(request.get("日志版本", 1)):
            request["日志已更正"] = True
            grant["日志版本已变更"] = True

        request["status"] = REQUEST_RETURNED
        request["pending"] = False
        request["可用"] = True
        request["返回时间"] = now_text()
        request["证据内容"] = str(content)
        request["经办人"] = operator or "事故调查员"
        return request, (
            f"取证申请 {request.get('取证申请号')} 已返回，"
            f"证据对应日志 {request.get('日志编号')} 第 {request.get('日志版本')} 版"
        )

    def list_requests(self, grant_id: int) -> tuple[list[dict[str, Any]], str]:
        grant = self.get_entry(grant_id)
        if grant is None:
            return [], f"{self.ENTITY} {grant_id} 不存在或已归档"
        return requests_for_grant(grant_id), ""


# ---------------------------------------------------------------------------
# 结案证据链评估
# ---------------------------------------------------------------------------

def _request_view(request: dict[str, Any]) -> dict[str, Any]:
    grant = store.find(GRANT_MODULE, int(request.get("授权记录编号", 0)))
    status = request.get("status", "")
    sufficient = status == REQUEST_RETURNED
    if sufficient:
        reason = "取证已返回，可作为原日志证据"
    elif status == REQUEST_PENDING:
        reason = "取证申请尚未返回，不足以继续结案"
    elif status == REQUEST_ABORTED:
        reason = "授权已撤回，取证申请中止，不足以继续结案"
    else:
        reason = f"取证申请状态为「{status}」，不能作为结案证据"
    return {
        "request_id": int(request.get("id", 0)),
        "request_code": request.get("取证申请号", ""),
        "grant_id": int(request.get("授权记录编号", 0)),
        "grant_code": request.get("授权单号", ""),
        "accident_code": request.get("事故编号", ""),
        "log_id": int(request.get("日志记录编号", 0)),
        "log_code": request.get("日志编号", ""),
        "log_version": int(request.get("日志版本", 0)),
        "fingerprint": request.get("内容指纹", ""),
        "status": status,
        "original": bool(request.get("原始申请")),
        "requester": request.get("申请人", ""),
        "requested_at": request.get("申请时间", ""),
        "returned_at": request.get("返回时间", ""),
        "content": request.get("证据内容", ""),
        "permission_at_evidence": request.get("取证时授权状态", ACTIVE),
        "permission_now": grant.get("status", "") if grant else "",
        "grant_revoked_at": grant.get("撤回时间", "") if grant else "",
        "sufficient": sufficient,
        "reason": reason,
    }


def _selected_evidence(
    accident_id: int,
    evidence_request_ids: list[int] | None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """返回 (选中证据, 冲突, 未授权/不可用申请)。

    未显式指定时，按日志分组，每个日志只选一份「已返回」证据，并优先
    选取该日志的原始取证申请；其它版本列为被替代，绝不混入同一结案。
    """
    requests = requests_for_accident(accident_id)
    by_id = {int(row.get("id", 0)): row for row in requests}
    selected: list[dict[str, Any]] = []
    conflicts: list[dict[str, Any]] = []
    invalid: list[dict[str, Any]] = []

    if evidence_request_ids is not None:
        seen: set[int] = set()
        per_log: dict[int, list[dict[str, Any]]] = {}
        for raw_id in evidence_request_ids:
            request_id = int(raw_id)
            if request_id in seen:
                continue
            seen.add(request_id)
            request = by_id.get(request_id)
            if request is None:
                other = store.find(REQUEST_MODULE, request_id)
                reason = (
                    f"取证申请 {request_id} 未获事故授权，不能计入结案证据"
                    if other is not None else f"取证申请 {request_id} 不存在"
                )
                invalid.append({"request_id": request_id, "reason": reason})
                continue
            view = _request_view(request)
            if not view["sufficient"]:
                invalid.append({
                    "request_id": request_id,
                    "log_code": view["log_code"],
                    "reason": view["reason"],
                })
                continue
            grant = store.find(GRANT_MODULE, view["grant_id"])
            if grant is None or int(grant.get("事故记录编号", 0)) != int(accident_id):
                invalid.append({
                    "request_id": request_id,
                    "log_code": view["log_code"],
                    "reason": f"日志 {view['log_code']} 未获事故授权，不能计入结案证据",
                })
                continue
            per_log.setdefault(view["log_id"], []).append(view)

        for log_id, views in per_log.items():
            versions = sorted({view["log_version"] for view in views})
            if len(versions) > 1:
                conflicts.append({
                    "log_id": log_id,
                    "log_code": views[0]["log_code"],
                    "versions": versions,
                    "reason": (
                        f"同一结案不能同时引用日志 {views[0]['log_code']} 的 "
                        + "、".join(f"v{version}" for version in versions)
                        + " 两个版本"
                    ),
                })
                continue
            views.sort(key=lambda item: (not item["original"], item["request_id"]))
            selected.append(views[0])
        return selected, conflicts, invalid

    returned = [row for row in requests if row.get("status") == REQUEST_RETURNED]
    per_log: dict[int, list[dict[str, Any]]] = {}
    for request in returned:
        view = _request_view(request)
        grant = store.find(GRANT_MODULE, view["grant_id"])
        if grant is None or int(grant.get("事故记录编号", 0)) != int(accident_id):
            continue
        per_log.setdefault(view["log_id"], []).append(view)
    for views in per_log.values():
        # 原始申请优先；若原申请中止/未返回，才使用同日志后续版本中最早的已返回证据。
        views.sort(key=lambda item: (not item["original"], item["request_id"]))
        selected.append(views[0])
    return selected, conflicts, invalid


def closure_assessment(
    accident_ref: Any,
    evidence_request_ids: list[int] | None = None,
) -> dict[str, Any]:
    """评估事故能否结案，并明确原取证申请是否足以继续。"""
    accident = resolve_accident(accident_ref)
    if accident is None:
        return {
            "ok": False,
            "can_close": False,
            "sufficient": False,
            "message": f"事故 {accident_ref} 不存在",
        }

    accident_id = int(accident["id"])
    code = accident_code(accident)
    grant_rows = grants_for_accident(accident_id)
    request_rows = requests_for_accident(accident_id)
    request_views = [_request_view(row) for row in request_rows]
    selected, conflicts, invalid = _selected_evidence(accident_id, evidence_request_ids)

    original_views = [view for view in request_views if view["original"]]
    original_sufficient = bool(original_views) and all(
        view["sufficient"] for view in original_views
    )

    logs: list[dict[str, Any]] = []
    log_ids = sorted({view["log_id"] for view in request_views})
    for log_id in log_ids:
        views = [view for view in request_views if view["log_id"] == log_id]
        views.sort(key=lambda item: (not item["original"], item["request_id"]))
        chosen = next((view for view in selected if view["log_id"] == log_id), None)
        original = next((view for view in views if view["original"]), views[0])
        logs.append({
            "log_id": log_id,
            "log_code": views[0]["log_code"],
            "versions": sorted({view["log_version"] for view in views}),
            "selected_version": chosen["log_version"] if chosen else None,
            "selected_request_id": chosen["request_id"] if chosen else None,
            "original_request_id": original["request_id"],
            "original_request_sufficient": original["sufficient"],
            "message": original["reason"],
            "requests": views,
        })

    if accident.get("status") == "已结案":
        snapshot = copy.deepcopy(accident.get("结案证据快照", []))
        return {
            "ok": True,
            "accident_id": accident_id,
            "accident_code": code,
            "accident_status": accident.get("status"),
            "closed": True,
            "can_close": False,
            "sufficient": True,
            "original_request_sufficient": True,
            "message": (
                f"事故 {code} 已结案，保留结案时的原证据许可与日志版本"
                f"（{len(snapshot)} 份原日志证据）"
            ),
            "evidence": snapshot,
            "selected_evidence": snapshot,
            "logs": logs,
            "conflicts": conflicts,
            "invalid_requests": invalid,
            "closure_snapshot": snapshot,
            "closed_at": accident.get("结案时间", ""),
        }

    can_close = (
        accident.get("status") == "已确认"
        and bool(selected)
        and not conflicts
        and not invalid
    )

    if accident.get("status") != "已确认":
        message = (
            f"事故 {code} 当前状态为「{accident.get('status')}」，"
            "需先确认事故才能提交结案"
        )
    elif invalid:
        message = "；".join(item["reason"] for item in invalid)
    elif conflicts:
        message = conflicts[0]["reason"]
    elif not selected:
        if request_views:
            pending = [view for view in request_views if not view["sufficient"]]
            detail = "；".join(
                f"原取证申请 {view['request_code']}：{view['reason']}" for view in pending
            )
            message = f"原取证申请尚不足以继续结案：{detail}"
        else:
            active = [grant for grant in grant_rows if grant.get("status") == ACTIVE]
            if active:
                covered = "、".join(
                    f"{grant.get('日志编号')} v{grant.get('日志版本')}" for grant in active
                )
                message = (
                    f"事故 {code} 已开通 {covered} 的受控共享，但还没有已返回的原日志证据，"
                    "请先由事故调查员完成取证"
                )
            else:
                message = (
                    f"事故 {code} 没有事故证据授权单覆盖的原日志证据，"
                    "必须先开通受控共享并完成取证"
                )
    else:
        summary = "、".join(
            f"{view['log_code']} v{view['log_version']}" for view in selected
        )
        message = f"可提交结案：使用 {len(selected)} 份原日志证据（{summary}）"
        if len(request_views) > len(selected):
            message += "；同一日志的其它版本/重复申请不计入结案"

    return {
        "ok": True,
        "accident_id": accident_id,
        "accident_code": code,
        "accident_status": accident.get("status"),
        "closed": False,
        "can_close": can_close,
        "sufficient": can_close,
        "original_request_sufficient": original_sufficient,
        "message": message,
        "evidence": selected,
        "selected_evidence": selected,
        "logs": logs,
        "grants": [
            {
                "grant_id": int(grant.get("id", 0)),
                "grant_code": grant.get("授权单号", ""),
                "status": grant.get("status", ""),
                "log_code": grant.get("日志编号", ""),
                "log_version": grant.get("日志版本", 0),
                "revoked_at": grant.get("撤回时间", ""),
                "revoke_reason": grant.get("撤回原因", ""),
            }
            for grant in grant_rows
        ],
        "conflicts": conflicts,
        "invalid_requests": invalid,
        "closure_snapshot": [],
        "closed_at": "",
    }


def close_accident(
    accident_ref: Any,
    evidence_request_ids: list[int] | None = None,
    operator: str = "事故调查员",
) -> tuple[dict[str, Any] | None, str]:
    """提交结案：校验并写入不可变证据快照。"""
    accident = resolve_accident(accident_ref)
    if accident is None:
        return None, f"事故 {accident_ref} 不存在"
    code = accident_code(accident)

    if accident.get("status") == "已结案":
        snapshot = accident.get("结案证据快照", [])
        summary = "、".join(
            f"{item.get('日志编号')} v{item.get('日志版本')}"
            for item in snapshot
        )
        return accident, (
            f"事故 {code} 已结案，保留原结案证据的许可和版本"
            + (f"（{summary}）" if summary else "")
        )

    assessment = closure_assessment(accident["id"], evidence_request_ids)
    if not assessment.get("can_close"):
        return None, str(assessment.get("message", "结案证据不满足要求"))

    snapshot: list[dict[str, Any]] = []
    for view in assessment["selected_evidence"]:
        request = store.find(REQUEST_MODULE, int(view["request_id"]))
        if request is None:
            continue
        grant = store.find(GRANT_MODULE, int(request.get("授权记录编号", 0)))
        snapshot.append({
            "证据申请号": request.get("取证申请号", ""),
            "授权单号": request.get("授权单号", ""),
            "授权记录编号": int(request.get("授权记录编号", 0)),
            "事故编号": code,
            "日志编号": request.get("日志编号", ""),
            "日志记录编号": int(request.get("日志记录编号", 0)),
            "日志版本": int(request.get("日志版本", 0)),
            "内容指纹": request.get("内容指纹", ""),
            # 取证时许可状态是结案证据的原始许可；结案时状态另存，便于审计。
            "取证时授权状态": request.get("取证时授权状态", ACTIVE),
            "结案时授权状态": grant.get("status", "") if grant else "",
            "授权时间": grant.get("授权时间", "") if grant else "",
            "撤回时间": grant.get("撤回时间", "") if grant else "",
            "返回时间": request.get("返回时间", ""),
            "证据内容": request.get("证据内容", ""),
        })
        request["用于结案"] = code
        if grant is not None:
            grant["用于结案"] = True

    if not snapshot:
        return None, f"事故 {code} 没有可写入结案的原日志证据"

    accident["status"] = "已结案"
    accident["pending"] = False
    accident["abnormal"] = False
    accident["结案时间"] = now_text()
    accident["结案人"] = operator or "事故调查员"
    accident["结案证据快照"] = copy.deepcopy(snapshot)

    # 结案后不再保留受控共享：事故名下仍在授权中的授权单一律撤回，其下尚未
    # 返回的取证申请随之中止。结案快照已经固定原证据的许可与版本，撤回不会
    # 改变已结案证据，只是停止继续对外共享日志。
    used_grant_ids = {item["授权记录编号"] for item in snapshot}
    for grant in grants_for_accident(int(accident["id"])):
        if grant.get("status") != ACTIVE:
            continue
        used = int(grant.get("id", 0)) in used_grant_ids
        EvidenceGrantService().revoke_grant(
            int(grant["id"]),
            reason=(
                f"事故 {code} 已结案"
                if used else f"事故 {code} 已结案，未使用授权自动撤回"
            ),
            operator="系统",
        )
    accident["结案证据摘要"] = "、".join(
        f"{item['日志编号']} v{item['日志版本']}" for item in snapshot
    )
    summary = "、".join(
        f"{item['日志编号']} v{item['日志版本']}" for item in snapshot
    )
    return accident, (
        f"事故 {code} 已结案：消费 {len(snapshot)} 份授权单覆盖的原日志证据（{summary}），"
        "已保留取证时许可与版本快照"
    )

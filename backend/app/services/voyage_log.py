"""航海日志领域服务：内容更正会产生新版本，原版本证据不受影响。

授权单与取证申请都按「日志编号 + 版本号 + 内容指纹」锁定证据。值班员
修正记录时旧版本进入版本历史，已有授权只覆盖原版本，需要重新签发。
"""
from __future__ import annotations

from typing import Any

from app.log_version import content_fingerprint
from app.services import evidence_grant as grants
from app.services.base import BaseModuleService
from app.store import store


class VoyageLogService(BaseModuleService):
    MODULE = "voyage_log"
    ENTITY = "日志条目"
    OPERATION_TERM = "签阅日志"
    LIST_FIELDS = [
        "日志编号", "航次编号", "记录时刻", "船位经纬度", "航速节",
        "海况等级", "事件描述", "值班人员", "备注说明",
    ]
    REQUIRED_FIELDS = ["航次编号", "记录时刻", "船位经纬度"]
    STATUS_ORDER = ["草稿", "待签阅", "已签阅", "已封存"]
    ACTION_RULES = {"签阅日志": "已签阅", "修正记录": "草稿", "封存日志": "已封存"}
    NEGATIVE_ACTIONS = []

    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str] | str]:
        entry, missing = super().create_entry(values)
        if entry is None:
            return None, missing
        entry["日志编号"] = f"V{entry['id']}"
        entry["版本号"] = 1
        entry["内容指纹"] = content_fingerprint(entry, 1)
        entry["版本历史"] = []
        entry["共享状态"] = "未共享"
        entry["共享对象"] = ""
        return entry, []

    def list_entries(self, **kwargs: Any) -> tuple[list[dict[str, Any]], int]:
        items, total = super().list_entries(**kwargs)
        for item in items:
            item.setdefault("日志编号", grants.log_code(item))
        return items, total

    # -- 修正记录：生成新版本 -------------------------------------------------
    def run_action(
        self,
        entry_id: int,
        action: str,
        values: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        values = dict(values or {})
        if action not in ("修正记录", "更正记录"):
            return super().run_action(entry_id, action, values)

        entry = self.get_entry(entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        if entry.get("status") == "已封存":
            return None, f"日志 {grants.log_code(entry)} 已封存，不能更正"

        reason = str(values.get("更正原因") or values.get("备注说明") or "").strip()
        if not reason:
            return None, "修正记录必须填写更正原因，便于追溯取证授权"

        changes = {
            field: values[field]
            for field in self.LIST_FIELDS
            if field in values and field not in ("日志编号", "备注说明")
        }
        if not changes:
            return None, "修正记录至少需要提交一个被更正的字段"

        old_version = int(entry.get("版本号", 1) or 1)
        history = entry.setdefault("版本历史", [])
        history.append({
            "版本号": old_version,
            "内容指纹": entry.get("内容指纹", ""),
            "记录时刻": entry.get("记录时刻", ""),
            "事件描述": entry.get("事件描述", ""),
            "更正时间": grants.now_text(),
            "更正原因": reason,
            "更正人": str(values.get("更正人") or entry.get("值班人员") or "值班员"),
            "被更正字段": {field: entry.get(field, "") for field in changes},
        })

        for field, value in changes.items():
            if field in self.LIST_FIELDS:
                entry[field] = value
        entry["版本号"] = old_version + 1
        entry["内容指纹"] = content_fingerprint(entry, old_version + 1)
        entry["status"] = "草稿"
        entry["pending"] = True

        grants.mark_grants_after_log_change(entry_id, old_version + 1)
        grants.refresh_log_sharing(entry_id)

        affected = [
            grant.get("授权单号") for grant in store.rows(grants.GRANT_MODULE)
            if int(grant.get("日志记录编号", 0)) == int(entry_id)
            and grant.get("status") == grants.ACTIVE
            and int(grant.get("日志版本", 0)) != old_version + 1
        ]
        message = (
            f"日志 {grants.log_code(entry)} 已更正为第 {old_version + 1} 版，"
            f"原第 {old_version} 版进入版本历史"
        )
        if affected:
            message += (
                f"；授权单 {'、'.join(str(code) for code in affected)} 只覆盖原版本，"
                "需撤回后按新版本重新签发"
            )
        return entry, message

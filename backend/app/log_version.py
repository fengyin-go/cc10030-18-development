"""航海日志版本与内容指纹：授权单和取证申请都按版本锁定证据。

这个模块刻意不依赖 store，避免数据仓库初始化时产生循环导入。
"""
from __future__ import annotations

import hashlib
from typing import Any

# 参与内容指纹的字段：只要其中任何一项更正，原日志版本即失效。
CONTENT_FIELDS = [
    "航次编号", "记录时刻", "船位经纬度", "航速节", "海况等级",
    "事件描述", "值班人员", "备注说明",
]


def content_fingerprint(values: dict[str, Any], version: int) -> str:
    payload = "\x1f".join(str(values.get(field, "")) for field in CONTENT_FIELDS)
    payload = f"v{version}\x1e{payload}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def normalise_log(row: dict[str, Any]) -> dict[str, Any]:
    """补齐日志编号、版本号和指纹；重复调用是幂等的。"""
    version = int(row.get("版本号", 1) or 1)
    row["日志编号"] = str(row.get("日志编号") or f"V{row.get('id', '')}")
    row["版本号"] = version
    if not row.get("内容指纹"):
        row["内容指纹"] = content_fingerprint(row, version)
    # 版本历史只保存被更正掉的旧版本；当前版本以行上的版本号/指纹为准。
    row.setdefault("版本历史", [])
    row.setdefault("共享状态", "未共享")
    row.setdefault("共享对象", "")
    return row

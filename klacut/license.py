"""KLACUT hoạt động hoàn toàn tự do (không khóa key, không giới hạn dùng thử 60 ngày).

Giữ nguyên giao diện hàm tương thích cho các module gọi lại (`require`, `check_command`, `is_locked`, `state`).
"""
from __future__ import annotations

LOCK_MSG = ""


class LicenseLocked(PermissionError):
    pass


def enforced() -> bool:
    return False


def machine_code() -> str:
    return ""


def check_key(text: str, mid: str | None = None) -> bool:
    return True


def state(refresh: bool = False) -> dict:
    return {"enforced": False, "mode": "open", "locked": False, "machine": ""}


def activate(text: str) -> bool:
    return True


def is_locked() -> bool:
    return False


def require(what: str = "") -> None:
    return None


def command_locked(name: str, kind: str = "edit") -> bool:
    return False


def check_command(name: str, kind: str = "edit") -> None:
    return None

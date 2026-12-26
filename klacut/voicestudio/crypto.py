"""Mã hóa dữ liệu giọng khi lưu (at rest).

Windows: DPAPI (CryptProtectData) — khóa gắn với TÀI KHOẢN Windows của bạn; chép file sang máy/tài khoản khác không mở được.
Thêm "entropy" = mã hồ sơ, nên file của hồ sơ này không giải mã được bằng mã hồ sơ khác.
Ngoài Windows: KHÔNG có mã hóa tương đương -> từ chối lưu, trừ khi bật KLACUT_VOICE_ALLOW_PLAIN=1 (chỉ dùng cho kiểm thử),
khi đó file được đánh dấu 'plain' rõ ràng.
"""
from __future__ import annotations

import os

MAGIC_DPAPI = b"ZVD1"
MAGIC_PLAIN = b"ZVP1"


class CryptoUnavailable(RuntimeError):
    pass


def mode() -> str:
    if os.name == "nt":
        return "dpapi"
    if os.environ.get("KLACUT_VOICE_ALLOW_PLAIN") == "1":
        return "plain-test"
    return "none"


def _dpapi(data: bytes, entropy: bytes, protect: bool) -> bytes:
    import ctypes
    from ctypes import wintypes

    class DATA_BLOB(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    def blob(b: bytes):
        buf = ctypes.create_string_buffer(b, len(b))
        return DATA_BLOB(len(b), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), buf
    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    P = ctypes.POINTER(DATA_BLOB)
    fn = crypt32.CryptProtectData if protect else crypt32.CryptUnprotectData
    fn.argtypes = [P, (ctypes.c_wchar_p if protect else ctypes.c_void_p), P, ctypes.c_void_p, ctypes.c_void_p,
                   wintypes.DWORD, P]
    fn.restype = wintypes.BOOL
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p
    inp, k1 = blob(data)
    ent, k2 = blob(entropy)
    out = DATA_BLOB()
    CRYPTPROTECT_UI_FORBIDDEN = 0x1
    ok = fn(ctypes.byref(inp), ("klacut-voice" if protect else None), ctypes.byref(ent), None, None,
            CRYPTPROTECT_UI_FORBIDDEN, ctypes.byref(out))
    if not ok:
        raise CryptoUnavailable(f"DPAPI lỗi (mã {ctypes.get_last_error()}) — sai tài khoản Windows hoặc file hỏng")
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        kernel32.LocalFree(ctypes.cast(out.pbData, ctypes.c_void_p))
        del k1, k2


def protect(data: bytes, profile_id: str) -> bytes:
    m = mode()
    if m == "dpapi":
        return MAGIC_DPAPI + _dpapi(data, profile_id.encode("utf-8"), True)
    if m == "plain-test":
        return MAGIC_PLAIN + data
    raise CryptoUnavailable("Máy này không có Windows DPAPI — không lưu được giọng ở dạng mã hóa.")


def unprotect(blob: bytes, profile_id: str) -> bytes:
    if blob[:4] == MAGIC_DPAPI:
        if os.name != "nt":
            raise CryptoUnavailable("File mã hóa DPAPI chỉ mở được trên Windows, đúng tài khoản đã tạo")
        return _dpapi(blob[4:], profile_id.encode("utf-8"), False)
    if blob[:4] == MAGIC_PLAIN:
        if mode() != "plain-test":
            raise CryptoUnavailable("File không mã hóa (chỉ dành cho kiểm thử) — từ chối mở")
        return blob[4:]
    raise CryptoUnavailable("Không phải file giọng của KLACUT")


def restrict_dir(path) -> dict:
    """Windows: chỉ tài khoản hiện tại (và SYSTEM) được đọc/ghi thư mục hồ sơ giọng."""
    if os.name != "nt":
        try:
            os.chmod(path, 0o700)
            return {"ok": True, "method": "chmod 700"}
        except Exception as e:
            return {"ok": False, "method": "chmod", "error": str(e)}
    import subprocess
    user = os.environ.get("USERNAME") or ""
    dom = os.environ.get("USERDOMAIN") or ""
    who = f"{dom}\\{user}" if dom else user
    cmd = ["icacls", str(path), "/inheritance:r", "/grant:r", f"{who}:(OI)(CI)F", "/grant:r", "SYSTEM:(OI)(CI)F"]
    p = subprocess.run(cmd, capture_output=True, text=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return {"ok": p.returncode == 0, "method": "icacls", "account": who,
            "error": (p.stderr or p.stdout)[-300:] if p.returncode else ""}

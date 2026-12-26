"""BẢO MẬT API KEY (Mốc 5, Phase 4).

Nơi lưu (thứ tự đọc): biến môi trường -> file mã hóa Windows DPAPI ~/.klacut/secrets/<provider>.key (gắn tài khoản
Windows hiện tại) -> config.json dạng chữ thường (CŨ, chỉ đọc cho tới khi chuyển đổi).
- Không ghi key ra log / dự án / preset / báo cáo; giao diện chỉ hiện 4 ký tự cuối.
- Chuyển đổi key cũ: mã hóa -> đọc lại đúng từng ký tự -> lưu bản khôi phục MÃ HÓA -> mới xóa bản chữ thường.
- ElevenLabs dùng sẵn kho DPAPI của tts_hub.elevenlabs (giữ nguyên chỗ lưu cũ).
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

from ..util import home_dir, load_config, save_config

LLM_PROVIDERS = ("gemini", "anthropic", "openai")
ENV = {"anthropic": ("ANTHROPIC_API_KEY",), "openai": ("OPENAI_API_KEY",), "gemini": ("GEMINI_API_KEY", "GOOGLE_API_KEY"),
       "tiktoday": ("TIKTODAY_API_KEY",)}
LABEL = {"gemini": "Google Gemini", "anthropic": "Anthropic Claude", "openai": "OpenAI", "elevenlabs": "ElevenLabs", "tiktoday": "TikToday"}


class KeyError_(RuntimeError):
    pass


def secrets_dir() -> Path:
    d = home_dir() / "secrets"
    d.mkdir(parents=True, exist_ok=True)
    try:
        from ..voicestudio import crypto
        crypto.restrict_dir(d)
    except Exception:                       # hạn chế quyền thư mục là thêm, không bắt buộc
        pass
    return d


def _path(p: str) -> Path:
    return secrets_dir() / f"{p}.key"


def _sid(p: str) -> str:
    return f"klacut-api-{p}"


def _check_name(p: str) -> None:
    if p not in LLM_PROVIDERS and p not in ("elevenlabs", "tiktoday"):
        raise KeyError_(f"Không quản lý key cho '{p}'")


def _write(p: str, key: str) -> None:
    from ..voicestudio import crypto
    blob = crypto.protect(key.encode("utf-8"), _sid(p))
    f = _path(p)
    tmp = f.with_suffix(".part")
    tmp.write_bytes(blob)
    os.replace(tmp, f)


def _read(p: str) -> str | None:
    f = _path(p)
    if not f.is_file():
        return None
    from ..voicestudio import crypto
    return crypto.unprotect(f.read_bytes(), _sid(p)).decode("utf-8")


def get(p: str, cfg: dict | None = None) -> str | None:
    """Key để GỌI API (chỉ dùng trong bộ nhớ, không in ra)."""
    if p == "elevenlabs":
        from ..tts_hub import elevenlabs as EL
        return EL._key() if EL.has_key() else None
    for e in ENV.get(p, ()):
        if os.environ.get(e):
            return os.environ[e]
    try:
        k = _read(p)
    except Exception:                       # file hỏng / sai tài khoản Windows -> coi như chưa có, báo ở status()
        k = None
    if k:
        return k
    cfg = cfg if cfg is not None else load_config()
    return (cfg.get("api_keys") or {}).get(p) or None


def status(p: str) -> dict:
    """Không trả key — chỉ nguồn lưu + 4 ký tự cuối."""
    _check_name(p)
    if p == "elevenlabs":
        from ..tts_hub import elevenlabs as EL
        if not EL.has_key():
            return {"provider": p, "source": None, "masked": None}
        try:
            k = EL._key()
            return {"provider": p, "source": "dpapi", "masked": "••••" + k[-4:]}
        except Exception as e:
            return {"provider": p, "source": "dpapi_error", "masked": None, "error": str(e)[:160]}
    for e in ENV[p]:
        if os.environ.get(e):
            return {"provider": p, "source": f"env:{e}", "masked": "••••" + os.environ[e][-4:]}
    if _path(p).is_file():
        try:
            k = _read(p)
            return {"provider": p, "source": "dpapi", "masked": "••••" + k[-4:]}
        except Exception as e:
            return {"provider": p, "source": "dpapi_error", "masked": None,
                    "error": f"không mở được file key mã hóa ({type(e).__name__}) — nhập lại key"}
    k = (load_config().get("api_keys") or {}).get(p)
    if k:
        return {"provider": p, "source": "plaintext_config", "masked": "••••" + k[-4:],
                "warning": "đang lưu dạng chữ thường trong config.json — nên chuyển sang mã hóa"}
    return {"provider": p, "source": None, "masked": None}


def all_status() -> list:
    return [status(p) for p in (*LLM_PROVIDERS, "elevenlabs")]


def set_key(p: str, key: str) -> dict:
    """Thêm / thay key: mã hóa DPAPI, đọc lại kiểm tra; xóa bản chữ thường cũ (nếu có) SAU khi kiểm tra đạt."""
    _check_name(p)
    key = (key or "").strip()
    if len(key) < 20 or any(c.isspace() for c in key):
        raise KeyError_("API key không hợp lệ (quá ngắn hoặc có khoảng trắng)")
    if p == "elevenlabs":
        from ..tts_hub import elevenlabs as EL
        EL.save_key(key)
        return status(p)
    _write(p, key)
    if _read(p) != key:
        raise KeyError_("Mã hóa key không kiểm tra lại được — giữ nguyên cấu hình cũ")
    cfg = load_config()
    if (cfg.get("api_keys") or {}).get(p):
        cfg["api_keys"].pop(p, None)
        save_config(cfg)
    return status(p)


def revoke(p: str) -> dict:
    """Thu hồi key KHỎI KLACUT (xóa file mã hóa + bản chữ thường nếu còn). Không thu hồi được phía nhà cung cấp —
    muốn vô hiệu hẳn thì xóa key trên trang quản lý của nhà cung cấp."""
    _check_name(p)
    removed = []
    if p == "elevenlabs":
        from ..tts_hub import elevenlabs as EL
        if EL.clear_key():
            removed.append("dpapi")
    else:
        if _path(p).is_file():
            _path(p).unlink()
            removed.append("dpapi")
        cfg = load_config()
        if (cfg.get("api_keys") or {}).get(p):
            cfg["api_keys"].pop(p, None)
            save_config(cfg)
            removed.append("plaintext_config")
    env = [e for e in ENV.get(p, ()) if os.environ.get(e)]
    return {"provider": p, "removed": removed, "still_in_env": env,
            "note": "Key vẫn còn hiệu lực ở phía nhà cung cấp cho tới khi bạn xóa nó trên trang của họ."}


def plaintext_in_config() -> list:
    return [p for p in LLM_PROVIDERS if (load_config().get("api_keys") or {}).get(p)]


def migrate() -> dict:
    """Chuyển key chữ thường trong config.json sang DPAPI. Thứ tự an toàn:
    1) mã hóa từng key + đọc lại khớp từng ký tự; 2) lưu BẢN KHÔI PHỤC (cũng mã hóa DPAPI) của các key cũ;
    3) chỉ khi 1–2 đạt mới xóa bản chữ thường khỏi config.json. Lỗi ở bước nào -> dừng, config giữ nguyên."""
    cfg = load_config()
    plain = {p: k for p, k in (cfg.get("api_keys") or {}).items() if p in LLM_PROVIDERS and k}
    if not plain:
        return {"migrated": [], "note": "Không có key chữ thường trong config.json"}
    done = []
    for p, k in plain.items():
        cur = None
        try:
            cur = _read(p)
        except Exception:                   # file cũ hỏng -> ghi lại từ bản trong config
            cur = None
        if cur and cur != k:
            raise KeyError_(f"{LABEL[p]}: đã có key mã hóa KHÁC key trong config.json — không tự chọn; hãy nhập lại key "
                            "đúng trong AI & Chi phí (config giữ nguyên)")
        if not cur:
            _write(p, k)
        if _read(p) != k:
            raise KeyError_(f"{LABEL[p]}: mã hóa không kiểm tra lại được — dừng, config.json giữ nguyên")
        done.append(p)
    from ..voicestudio import crypto
    stamp = time.strftime("%Y%m%d_%H%M%S")
    rec = secrets_dir() / f"khoi_phuc_key_cu_{stamp}.dpapi"
    rec.write_bytes(crypto.protect(json.dumps(plain).encode("utf-8"), "klacut-api-recovery"))
    if json.loads(crypto.unprotect(rec.read_bytes(), "klacut-api-recovery").decode("utf-8")) != plain:
        raise KeyError_("Bản khôi phục không đọc lại được — dừng, config.json giữ nguyên")
    cfg = load_config()
    for p in done:
        cfg["api_keys"].pop(p, None)
    save_config(cfg)
    return {"migrated": done, "recovery": rec.name,
            "note": "Đã mã hóa và xóa bản chữ thường khỏi config.json. Bản khôi phục (mã hóa) ở secrets/."}


def restore_from_recovery(name: str) -> dict:
    """Khôi phục key từ bản khôi phục mã hóa VÀO kho mã hóa (không ghi lại chữ thường)."""
    from ..voicestudio import crypto
    f = secrets_dir() / Path(name).name
    plain = json.loads(crypto.unprotect(f.read_bytes(), "klacut-api-recovery").decode("utf-8"))
    for p, k in plain.items():
        if p in LLM_PROVIDERS:
            _write(p, k)
    return {"restored": sorted(plain)}


def plaintext_backups() -> list:
    """Các file sao lưu config CŨ trong ~/.klacut có thể còn key chữ thường (chỉ liệt kê tên, không mở nội dung ra
    ngoài, không xóa — để bạn tự quyết)."""
    out = []
    for f in sorted(home_dir().glob("config.json.bak*")):
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        ks = [p for p, k in (d.get("api_keys") or {}).items() if k]
        if ks:
            out.append({"file": f.name, "providers": ks})
    return out

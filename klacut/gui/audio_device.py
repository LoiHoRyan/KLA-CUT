"""Đầu ra âm thanh của KLACUT luôn theo LOA MẶC ĐỊNH HIỆN TẠI của Windows.

Lỗi gốc (14/11/2026): Qt 6 gắn mỗi QAudioOutput với thiết bị mặc định TẠI LÚC TẠO và không tự đổi khi Windows đổi
loa mặc định (cắm / rút tai nghe, loa màn hình HDMI, Elgato Wave Link, UltraViewer…). Trình phát Timeline tạo lúc mở app
nên vẫn phát vào thiết bị cũ (ví dụ loa HDMI của màn hình) trong khi DỰNG NHANH (tạo sau) phát ra thiết bị mới -> người
dùng thấy "dự án mới mất tiếng" dù dữ liệu, bản xem trước và MP4 xuất đều có tiếng.

Cách làm: mọi QAudioOutput đăng ký bằng follow_default(); module theo dõi thiết bị mặc định (tín hiệu audioOutputsChanged
của QMediaDevices + kiểm tra nhẹ mỗi 1,5 giây) và chuyển các đầu ra sang thiết bị mặc định mới, kể cả khi đang phát.
Không đổi âm lượng, không tắt / bật tiếng, không đụng dữ liệu dự án."""
from __future__ import annotations

import sys

_outs: list = []
_state: dict = {"devices": None, "timer": None, "default_id": None}


def _default():
    from PySide6.QtMultimedia import QMediaDevices
    return QMediaDevices.defaultAudioOutput()


def _apply(out, dev=None) -> bool:
    """Chuyển 1 đầu ra sang thiết bị mặc định nếu đang khác. Trả True nếu có đổi."""
    dev = dev if dev is not None else _default()
    if dev.isNull():
        return False
    if out.device().id() != dev.id():
        out.setDevice(dev)
        return True
    return False


def refresh_all() -> int:
    """Áp thiết bị mặc định hiện tại cho mọi đầu ra còn sống. Trả số đầu ra đã đổi."""
    dev = _default()
    _state["default_id"] = bytes(dev.id()) if not dev.isNull() else None
    n, alive = 0, []
    for o in _outs:
        try:
            n += _apply(o, dev)
            alive.append(o)
        except RuntimeError:            # đối tượng Qt đã bị xóa (cửa sổ đóng) -> bỏ khỏi danh sách
            continue
    _outs[:] = alive
    if n:
        print(f"[KLACUT] Âm thanh: chuyển {n} đầu ra sang thiết bị mặc định '{dev.description()}'", file=sys.stderr)
    return n


def _poll():
    dev = _default()
    did = bytes(dev.id()) if not dev.isNull() else None
    if did != _state["default_id"]:
        refresh_all()


def follow_default(out):
    """Đăng ký 1 QAudioOutput: đặt ngay về thiết bị mặc định và tự theo khi Windows đổi thiết bị. Trả lại `out`."""
    try:
        from PySide6.QtCore import QCoreApplication, QTimer
        from PySide6.QtMultimedia import QMediaDevices
        if _state["devices"] is None:
            _state["devices"] = QMediaDevices()
            _state["devices"].audioOutputsChanged.connect(refresh_all)
            app = QCoreApplication.instance()
            if app is not None:
                t = QTimer(app)
                t.setInterval(1500)
                t.timeout.connect(_poll)
                t.start()
                _state["timer"] = t
        _outs.append(out)
        _apply(out)
        if _state["default_id"] is None:
            d = _default()
            _state["default_id"] = bytes(d.id()) if not d.isNull() else None
    except Exception as e:              # thiếu QtMultimedia / backend: giữ hành vi cũ, báo ra stderr
        print(f"[KLACUT] Không theo dõi được thiết bị âm thanh mặc định: {e}", file=sys.stderr)
    return out


def ensure_default(out) -> None:
    """Gọi ngay trước khi phát: chắc chắn đầu ra đang ở thiết bị mặc định."""
    try:
        _apply(out)
    except Exception as e:
        print(f"[KLACUT] Không đặt được thiết bị âm thanh mặc định: {e}", file=sys.stderr)


def describe() -> dict:
    """Thông tin chẩn đoán: thiết bị mặc định + thiết bị của từng đầu ra đã đăng ký."""
    d = _default()
    out = []
    for o in list(_outs):
        try:
            out.append(o.device().description())
        except RuntimeError:
            continue
    return {"default": d.description() if not d.isNull() else None, "outputs": out}

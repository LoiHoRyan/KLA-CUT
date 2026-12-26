"""Bộ icon vector: nét kiểu Lucide (SVG qua QtSvg) + bộ vẽ QPainter cũ làm dự phòng. icon('play') -> QIcon nhiều trạng thái."""
from __future__ import annotations

import math

_CACHE: dict = {}


def _draw(name: str, p, col, acc) -> None:
    from PySide6.QtCore import QPointF, QRectF, Qt
    from PySide6.QtGui import QBrush, QPainterPath, QPen, QPolygonF

    def pen(w=5.0, c=col):
        pn = QPen(c, w)
        pn.setCapStyle(Qt.PenCapStyle.RoundCap)
        pn.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        p.setPen(pn)
        p.setBrush(Qt.BrushStyle.NoBrush)

    def fill(c=col):
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(c))

    def poly(*pts):
        return QPolygonF([QPointF(x, y) for x, y in pts])

    def line(*pts):
        for (x1, y1), (x2, y2) in zip(pts, pts[1:]):
            p.drawLine(QPointF(x1, y1), QPointF(x2, y2))

    R = QRectF
    if name == 'pointer':
        fill(); p.drawPolygon(poly((14, 6), (50, 35), (33, 37), (25, 55)))
    elif name == 'hand':
        pen(5); p.drawRoundedRect(R(15, 24, 35, 32), 12, 12)
        for x, y in ((20, 13), (29, 8), (38, 11), (47, 18)):
            line((x, 34), (x, y))
    elif name in ('trim', 'roll', 'slip', 'stretch', 'transition'):
        pen(4); line((12, 12), (12, 52)); line((52, 12), (52, 52))
        if name == 'transition':
            line((16, 16), (48, 48)); line((16, 48), (48, 16))
        else:
            line((18, 32), (46, 32)); line((24, 24), (16, 32), (24, 40)); line((40, 24), (48, 32), (40, 40))
            if name == 'roll':
                line((32, 10), (32, 54))
            if name == 'slip':
                line((23, 12), (23, 52)); line((41, 12), (41, 52))
    elif name == 'pen':
        pen(4); p.drawPolygon(poly((12, 47), (23, 18), (49, 9), (43, 36), (12, 47)))
        line((12, 47), (34, 25)); p.drawEllipse(R(29, 20, 9, 9))
    elif name == 'rectangle':
        pen(4); p.drawRect(R(10, 13, 44, 38))
    elif name == 'filter':
        pen(4); p.drawEllipse(R(10, 16, 28, 30)); p.drawEllipse(R(27, 16, 28, 30))
    elif name == 'template':
        pen(4); p.drawRect(R(9, 12, 46, 40)); line((9, 25), (55, 25)); line((29, 25), (29, 52))
    elif name == 'avatar':
        pen(4); p.drawRoundedRect(R(8, 8, 48, 48), 6, 6); p.drawEllipse(R(23, 15, 18, 18)); p.drawArc(R(17, 35, 30, 26), 0, 180 * 16)
    elif name == "play":
        fill(); p.drawPolygon(poly((20, 12), (52, 32), (20, 52)))
    elif name == "pause":
        fill(); p.drawRoundedRect(R(16, 12, 11, 40), 3, 3); p.drawRoundedRect(R(37, 12, 11, 40), 3, 3)
    elif name == "prev":
        fill(); p.drawRect(R(12, 14, 6, 36)); p.drawPolygon(poly((52, 14), (22, 32), (52, 50)))
    elif name == "next":
        fill(); p.drawRect(R(46, 14, 6, 36)); p.drawPolygon(poly((12, 14), (42, 32), (12, 50)))
    elif name == "back":
        fill(); p.drawPolygon(poly((32, 16), (10, 32), (32, 48))); p.drawPolygon(poly((54, 16), (32, 32), (54, 48)))
    elif name == "fwd":
        fill(); p.drawPolygon(poly((10, 16), (32, 32), (10, 48))); p.drawPolygon(poly((32, 16), (54, 32), (32, 48)))
    elif name == "import":
        pen(); line((32, 8), (32, 38)); line((20, 27), (32, 39), (44, 27)); line((10, 42), (10, 54), (54, 54), (54, 42))
    elif name == "export":
        pen(); line((32, 40), (32, 10)); line((20, 21), (32, 9), (44, 21)); line((10, 42), (10, 54), (54, 54), (54, 42))
    elif name == "undo":
        pen(); path = QPainterPath(QPointF(20, 26)); path.cubicTo(QPointF(34, 14), QPointF(56, 22), QPointF(50, 44))
        p.drawPath(path); line((12, 14), (18, 28), (32, 24))
    elif name == "redo":
        pen(); path = QPainterPath(QPointF(44, 26)); path.cubicTo(QPointF(30, 14), QPointF(8, 22), QPointF(14, 44))
        p.drawPath(path); line((52, 14), (46, 28), (32, 24))
    elif name == "cut":
        pen(4.5); p.drawEllipse(R(10, 38, 14, 14)); p.drawEllipse(R(40, 38, 14, 14))
        line((21, 40), (46, 10)); line((43, 40), (18, 10))
    elif name == "trash":
        pen(); line((12, 16), (52, 16)); line((26, 16), (26, 9), (38, 9), (38, 16))
        p.drawRoundedRect(R(17, 22, 30, 32), 4, 4); line((27, 30), (27, 46)); line((37, 30), (37, 46))
    elif name == "magnet":
        pen(7); path = QPainterPath(QPointF(16, 12)); path.lineTo(16, 34); path.arcTo(R(16, 18, 32, 32), 180, 180)
        path.lineTo(48, 12); p.drawPath(path)
        pen(7, acc); line((16, 12), (16, 18)); line((48, 12), (48, 18))
    elif name == "fit":
        pen(); line((10, 22), (10, 10), (22, 10)); line((42, 10), (54, 10), (54, 22)); line((54, 42), (54, 54), (42, 54))
        line((22, 54), (10, 54), (10, 42)); line((22, 32), (42, 32))
    elif name == "render":
        pen(); p.drawRoundedRect(R(8, 14, 48, 36), 5, 5); fill(acc); p.drawPolygon(poly((27, 23), (41, 32), (27, 41)))
    elif name == "new":
        pen(); line((18, 8), (40, 8), (50, 18), (50, 56), (14, 56), (14, 8), (18, 8)); line((32, 26), (32, 46)); line((22, 36), (42, 36))
    elif name == "folder":
        pen(); line((8, 18), (8, 52), (56, 52), (56, 22), (30, 22), (24, 14), (8, 14), (8, 18))
    elif name == "text":
        pen(6); line((14, 14), (50, 14)); line((32, 14), (32, 52)); pen(4); line((24, 52), (40, 52))
    elif name == "captions":
        pen(); p.drawRoundedRect(R(8, 14, 48, 36), 6, 6); pen(4.5, acc)
        line((16, 30), (30, 30)); line((34, 30), (48, 30)); line((16, 40), (40, 40))
    elif name == "music":
        pen(); line((24, 46), (24, 12), (50, 8), (50, 40)); fill(); p.drawEllipse(R(12, 40, 14, 12)); p.drawEllipse(R(38, 34, 14, 12))
    elif name == "wave":
        pen(4.5); xs = range(10, 56, 6)
        for i, x in enumerate(xs):
            h = [6, 14, 22, 12, 26, 16, 8, 18][i % 8]
            line((x, 32 - h / 2 - 4), (x, 32 + h / 2 + 4))
    elif name == "sparkle":
        fill(acc)
        for cx, cy, s in ((30, 32, 20), (49, 15, 9), (50, 48, 7)):
            p.drawPolygon(poly((cx, cy - s), (cx + s * 0.22, cy - s * 0.22), (cx + s, cy), (cx + s * 0.22, cy + s * 0.22),
                               (cx, cy + s), (cx - s * 0.22, cy + s * 0.22), (cx - s, cy), (cx - s * 0.22, cy - s * 0.22)))
    elif name == "person":
        fill(); p.drawEllipse(R(22, 8, 20, 20)); path = QPainterPath(QPointF(10, 56)); path.cubicTo(QPointF(10, 34), QPointF(54, 34), QPointF(54, 56))
        p.drawPath(path)
    elif name == "beat":
        pen(4.5)
        for i, h in enumerate((14, 30, 20, 40, 24, 34, 12)):
            x = 10 + i * 7.3
            line((x, 32 - h / 2), (x, 32 + h / 2))
        pen(3, acc); line((6, 32), (58, 32))
    elif name == "sticker":
        pen(); path = QPainterPath(QPointF(32, 8)); path.arcTo(R(8, 8, 48, 48), 90, 270); path.lineTo(56, 32); path.lineTo(32, 8)
        p.drawPath(path); line((32, 56), (56, 32))
        fill(); p.drawEllipse(R(22, 24, 6, 6)); p.drawEllipse(R(36, 24, 6, 6))
    elif name == "settings":
        pen(5); p.drawEllipse(R(22, 22, 20, 20))
        for k in range(8):
            a = k * math.pi / 4
            line((32 + 15 * math.cos(a), 32 + 15 * math.sin(a)), (32 + 24 * math.cos(a), 32 + 24 * math.sin(a)))
    elif name == "agent":
        pen(); p.drawRoundedRect(R(12, 18, 40, 32), 9, 9); line((32, 18), (32, 9)); fill(acc)
        p.drawEllipse(R(29, 5, 7, 7)); p.drawEllipse(R(21, 29, 8, 8)); p.drawEllipse(R(35, 29, 8, 8))
    elif name == "history":
        pen(); p.drawArc(R(10, 10, 44, 44), 90 * 16, 300 * 16); line((32, 20), (32, 33), (42, 38)); line((10, 18), (12, 30), (24, 28))
    elif name == "film":
        pen(); p.drawRoundedRect(R(8, 12, 48, 40), 4, 4); line((18, 12), (18, 52)); line((46, 12), (46, 52))
        fill()
        for y in (17, 27, 37, 45):
            p.drawRect(R(10, y, 5, 4)); p.drawRect(R(49, y, 5, 4))
    elif name == "image":
        pen(); p.drawRoundedRect(R(8, 12, 48, 40), 5, 5); fill(acc); p.drawEllipse(R(40, 18, 9, 9))
        fill(); p.drawPolygon(poly((12, 48), (26, 30), (36, 42), (42, 36), (52, 48)))
    elif name == "library":
        pen(); p.drawRoundedRect(R(8, 8, 21, 21), 4, 4); p.drawRoundedRect(R(35, 8, 21, 21), 4, 4)
        p.drawRoundedRect(R(8, 35, 21, 21), 4, 4); fill(acc); p.drawRoundedRect(R(35, 35, 21, 21), 4, 4)
    elif name == "reference":
        pen(); p.drawRoundedRect(R(6, 14, 36, 30), 5, 5); fill(); p.drawPolygon(poly((19, 22), (31, 29), (19, 36)))
        fill(acc)
        for cx, cy, s in ((50, 18, 9), (52, 44, 6)):
            p.drawPolygon(poly((cx, cy - s), (cx + s * 0.25, cy - s * 0.25), (cx + s, cy), (cx + s * 0.25, cy + s * 0.25),
                               (cx, cy + s), (cx - s * 0.25, cy + s * 0.25), (cx - s, cy), (cx - s * 0.25, cy - s * 0.25)))
    elif name == "plus":
        pen(6); line((32, 12), (32, 52)); line((12, 32), (52, 32))
    elif name == "eye":
        pen(4.5); path = QPainterPath(QPointF(6, 32)); path.cubicTo(QPointF(20, 12), QPointF(44, 12), QPointF(58, 32))
        path.cubicTo(QPointF(44, 52), QPointF(20, 52), QPointF(6, 32)); p.drawPath(path); fill(); p.drawEllipse(R(25, 25, 14, 14))
    elif name == "lock":
        pen(); p.drawRoundedRect(R(14, 28, 36, 26), 4, 4); p.drawArc(R(20, 10, 24, 30), 0, 180 * 16)
    elif name == "speaker":
        fill(); p.drawPolygon(poly((10, 24), (22, 24), (36, 12), (36, 52), (22, 40), (10, 40)))
        pen(4.5); p.drawArc(R(30, 20, 18, 24), -60 * 16, 120 * 16); p.drawArc(R(30, 12, 28, 40), -60 * 16, 120 * 16)
    elif name == "zoom_in":
        pen(); p.drawEllipse(R(10, 10, 32, 32)); line((38, 38), (54, 54)); line((26, 19), (26, 33)); line((19, 26), (33, 26))
    elif name == "zoom_out":
        pen(); p.drawEllipse(R(10, 10, 32, 32)); line((38, 38), (54, 54)); line((19, 26), (33, 26))
    else:   # chấm tròn mặc định
        fill(); p.drawEllipse(R(22, 22, 20, 20))


# ------------------------------------------------------------------ bộ icon nét kiểu Lucide (SVG, nét 2px, bo tròn)
# (thân SVG trong hệ 24×24, tô đặc?) — tên cũ được giữ để mọi chỗ gọi icon('...') vẫn chạy
SVG = {
    "film": ('<rect width="18" height="18" x="3" y="3" rx="2"/><path d="M7 3v18M3 7.5h4M3 12h18M3 16.5h4M17 3v18M17 7.5h4M17 16.5h4"/>', False),
    "music": ('<path d="M9 18V5l12-2v13"/><circle cx="6" cy="18" r="3"/><circle cx="18" cy="16" r="3"/>', False),
    "text": ('<path d="M4 7V4h16v3M9 20h6M12 4v16"/>', False),
    "sticker": ('<path d="M15.5 3H5a2 2 0 0 0-2 2v14c0 1.1.9 2 2 2h14a2 2 0 0 0 2-2V8.5L15.5 3Z"/><path d="M15 3v6h6"/>'
                '<path d="M8 13h.01M16 13h.01"/><path d="M10 16s.8 1 2 1c1.3 0 2-1 2-1"/>', False),
    "sparkle": ('<path d="M9.94 15.5A2 2 0 0 0 8.5 14.06l-6.14-1.58a.5.5 0 0 1 0-.96L8.5 9.94A2 2 0 0 0 9.94 8.5l1.58-6.14a.5.5 0 0 1 '
                '.96 0L14.06 8.5A2 2 0 0 0 15.5 9.94l6.14 1.58a.5.5 0 0 1 0 .96L15.5 14.06a2 2 0 0 0-1.44 1.44l-1.58 6.14a.5.5 0 0 1-.96 0z"/>'
                '<path d="M20 3v4M22 5h-4M4 17v2M5 18H3"/>', False),
    "transition": ('<path d="M4 5l16 14V5L4 19z"/>', False),
    "captions": ('<rect width="18" height="14" x="3" y="5" rx="2"/><path d="M7 15h4M15 15h2M7 11h2M13 11h4"/>', False),
    "filter": ('<circle cx="12" cy="8.5" r="5"/><circle cx="8.5" cy="15" r="5"/><circle cx="15.5" cy="15" r="5"/>', False),
    "adjust": ('<path d="M21 4h-7M10 4H3M21 12h-9M8 12H3M21 20h-5M12 20H3M14 2v4M8 10v4M16 18v4"/>', False),
    "template": ('<path d="M12.83 2.18a2 2 0 0 0-1.66 0L2.6 6.08a1 1 0 0 0 0 1.83l8.58 3.91a2 2 0 0 0 1.66 0l8.58-3.9a1 1 0 0 0 0-1.83Z"/>'
                 '<path d="m22 17.65-9.17 4.16a2 2 0 0 1-1.66 0L2 17.65"/><path d="m22 12.65-9.17 4.16a2 2 0 0 1-1.66 0L2 12.65"/>', False),
    "avatar": ('<rect width="18" height="18" x="3" y="3" rx="2"/><circle cx="12" cy="10" r="3"/>'
               '<path d="M7 21v-2a2 2 0 0 1 2-2h6a2 2 0 0 1 2 2v2"/>', False),
    "ai": ('<rect x="2.5" y="4" width="19" height="16" rx="4"/><path d="M6.8 16 9.4 8l2.6 8M7.7 13.3h3.4M16 8v8"/>', False),
    "search": ('<circle cx="11" cy="11" r="8"/><path d="m21 21-4.3-4.3"/>', False),
    "package": ('<path d="M11 21.73a2 2 0 0 0 2 0l7-4A2 2 0 0 0 21 16V8a2 2 0 0 0-1-1.73l-7-4a2 2 0 0 0-2 0l-7 4A2 2 0 0 0 3 8v8a2 2 0 0 0 1 1.73z"/>'
                '<path d="M12 22V12M3.3 7 12 12l8.7-5M7.5 4.27l9 5.15"/>', False),
    "export": ('<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><path d="M17 8l-5-5-5 5M12 3v12"/>', False),
    "import": ('<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><path d="M7 10l5 5 5-5M12 15V3"/>', False),
    "upload_cloud": ('<path d="M4 14.9A7 7 0 1 1 15.7 8h1.8a4.5 4.5 0 0 1 2.5 8.2"/><path d="M12 12v9M16 16l-4-4-4 4"/>', False),
    "cloud_check": ('<path d="m17 15-5.5 5.5L9 18"/><path d="M5 17.74A7 7 0 1 1 15.71 10h1.79a4.5 4.5 0 0 1 1.5 8.74"/>', False),
    "settings": ('<path d="M12.22 2h-.44a2 2 0 0 0-2 2v.18a2 2 0 0 1-1 1.73l-.43.25a2 2 0 0 1-2 0l-.15-.08a2 2 0 0 0-2.73.73l-.22.38'
                 'a2 2 0 0 0 .73 2.73l.15.1a2 2 0 0 1 1 1.72v.51a2 2 0 0 1-1 1.74l-.15.09a2 2 0 0 0-.73 2.73l.22.38a2 2 0 0 0 2.73.73'
                 'l.15-.08a2 2 0 0 1 2 0l.43.25a2 2 0 0 1 1 1.73V20a2 2 0 0 0 2 2h.44a2 2 0 0 0 2-2v-.18a2 2 0 0 1 1-1.73l.43-.25'
                 'a2 2 0 0 1 2 0l.15.08a2 2 0 0 0 2.73-.73l.22-.39a2 2 0 0 0-.73-2.73l-.15-.08a2 2 0 0 1-1-1.74v-.5a2 2 0 0 1 1-1.74'
                 'l.15-.09a2 2 0 0 0 .73-2.73l-.22-.38a2 2 0 0 0-2.73-.73l-.15.08a2 2 0 0 1-2 0l-.43-.25a2 2 0 0 1-1-1.73V4a2 2 0 0 0-2-2z"/>'
                 '<circle cx="12" cy="12" r="3"/>', False),
    "props": ('<path d="M20 7h-9M14 17H5"/><circle cx="17" cy="17" r="3"/><circle cx="7" cy="7" r="3"/>', False),
    "menu": ('<path d="M4 6h16M4 12h16M4 18h16"/>', False),
    "workspace": ('<rect width="7" height="7" x="3" y="3" rx="1"/><rect width="7" height="7" x="14" y="3" rx="1"/>'
                  '<rect width="7" height="7" x="14" y="14" rx="1"/><rect width="7" height="7" x="3" y="14" rx="1"/>', False),
    "folder": ('<path d="M20 20a2 2 0 0 0 2-2V8a2 2 0 0 0-2-2h-7.9a2 2 0 0 1-1.69-.9L9.6 3.9A2 2 0 0 0 7.93 3H4a2 2 0 0 0-2 2v13'
               'a2 2 0 0 0 2 2Z"/>', False),
    "new": ('<path d="M15 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V7Z"/><path d="M14 2v4a2 2 0 0 0 2 2h4M9 15h6M12 18v-6"/>', False),
    "video": ('<path d="m16 13 5.22 3.48a.5.5 0 0 0 .78-.42V7.87a.5.5 0 0 0-.75-.43L16 10.5"/><rect x="2" y="6" width="14" height="12" rx="2"/>', False),
    "image": ('<rect width="18" height="18" x="3" y="3" rx="2"/><circle cx="9" cy="9" r="2"/><path d="m21 15-3.09-3.09a2 2 0 0 0-2.82 0L6 21"/>', False),
    "library": ('<path d="M2 3h6a4 4 0 0 1 4 4v14a3 3 0 0 0-3-3H2z"/><path d="M22 3h-6a4 4 0 0 0-4 4v14a3 3 0 0 1 3-3h7z"/>', False),
    "agent": ('<path d="M12 8V4H8"/><rect width="16" height="12" x="4" y="8" rx="2"/><path d="M2 14h2M20 14h2M15 13v2M9 13v2"/>', False),
    "pointer": ('<path d="M4.04 4.69a.5.5 0 0 1 .65-.65l16 6.5a.5.5 0 0 1-.06.95l-6.13 1.58a2 2 0 0 0-1.43 1.43l-1.58 6.13a.5.5 0 0 1-.95.06z"/>', False),
    "cut": ('<circle cx="6" cy="6" r="3"/><path d="M8.12 8.12 12 12M20 4 8.12 15.88"/><circle cx="6" cy="18" r="3"/><path d="M14.8 14.8 20 20"/>', False),
    # Track Select Forward / Backward (kiểu Premiere): vạch đứt + mũi tên về cuối / về đầu
    "track_fwd": ('<path d="M4 4v16" stroke-dasharray="2.5 2.5"/><path d="M8 7h5M8 12h11M8 17h5"/><path d="m16 9 3 3-3 3"/>',
                  False),
    "track_bwd": ('<path d="M20 4v16" stroke-dasharray="2.5 2.5"/><path d="M11 7h5M5 12h11M11 17h5"/><path d="m8 9-3 3 3 3"/>',
                  False),
    "hand": ('<path d="M18 11V6a2 2 0 0 0-4 0"/><path d="M14 10V4a2 2 0 0 0-4 0v2"/><path d="M10 10.5V6a2 2 0 0 0-4 0v8"/>'
             '<path d="M18 8a2 2 0 1 1 4 0v6a8 8 0 0 1-8 8h-2c-2.8 0-4.5-.86-5.99-2.34l-3.6-3.6a2 2 0 0 1 2.83-2.82L7 15"/>', False),
    "zoom_in": ('<circle cx="11" cy="11" r="8"/><path d="M21 21l-4.35-4.35M11 8v6M8 11h6"/>', False),
    "zoom_out": ('<circle cx="11" cy="11" r="8"/><path d="M21 21l-4.35-4.35M8 11h6"/>', False),
    "split": ('<path d="M12 3v18M8 8l-4 4 4 4M16 8l4 4-4 4"/>', False),
    "undo": ('<path d="M9 14 4 9l5-5"/><path d="M4 9h10.5a5.5 5.5 0 0 1 0 11H11"/>', False),
    "redo": ('<path d="m15 14 5-5-5-5"/><path d="M20 9H9.5a5.5 5.5 0 0 0 0 11H13"/>', False),
    "trash": ('<path d="M3 6h18M19 6v14c0 1-1 2-2 2H7c-1 0-2-1-2-2V6M8 6V4c0-1 1-2 2-2h4c1 0 2 1 2 2M10 11v6M14 11v6"/>', False),
    "fit": ('<path d="M8 3H5a2 2 0 0 0-2 2v3M21 8V5a2 2 0 0 0-2-2h-3M3 16v3a2 2 0 0 0 2 2h3M16 21h3a2 2 0 0 0 2-2v-3"/>', False),
    "expand": ('<path d="M15 3h6v6M9 21H3v-6M21 3l-7 7M3 21l7-7"/>', False),
    "render": ('<path d="M10 7.75a.75.75 0 0 1 1.14-.64l3.67 2.25a.75.75 0 0 1 0 1.28l-3.67 2.25a.75.75 0 0 1-1.14-.64z"/>'
               '<path d="M12 17v4M8 21h8"/><rect x="2" y="3" width="20" height="14" rx="2"/>', False),
    "monitor": ('<rect width="20" height="14" x="2" y="3" rx="2"/><path d="M8 21h8M12 17v4"/>', False),
    "play": ('<path d="M6 3.8v16.4a1 1 0 0 0 1.5.86l13.7-8.2a1 1 0 0 0 0-1.72L7.5 2.94A1 1 0 0 0 6 3.8z"/>', True),
    "pause": ('<rect x="14" y="4" width="4.5" height="16" rx="1"/><rect x="5.5" y="4" width="4.5" height="16" rx="1"/>', True),
    "stop": ('<rect x="5" y="5" width="14" height="14" rx="1.5"/>', True),
    "prev": ('<path d="M19 20 9 12l10-8z"/><rect x="4" y="4" width="2.6" height="16" rx="1"/>', True),
    "next": ('<path d="M5 4l10 8-10 8z"/><rect x="17.4" y="4" width="2.6" height="16" rx="1"/>', True),
    "back": ('<path d="M11 19 2 12l9-7zM22 19l-9-7 9-7z"/>', True),
    "fwd": ('<path d="M13 19l9-7-9-7zM2 19l9-7-9-7z"/>', True),
    "speaker": ('<path d="M11 4.7a.7.7 0 0 0-1.2-.5L6.41 7.59A1.4 1.4 0 0 1 5.42 8H3a1 1 0 0 0-1 1v6a1 1 0 0 0 1 1h2.42a1.4 1.4 0 0 1 '
                '.99.41l3.39 3.39A.7.7 0 0 0 11 19.3z"/><path d="M16 9a5 5 0 0 1 0 6M19.36 18.36a9 9 0 0 0 0-12.72"/>', False),
    "eye": ('<path d="M2.06 12.35a1 1 0 0 1 0-.7 10.75 10.75 0 0 1 19.88 0 1 1 0 0 1 0 .7 10.75 10.75 0 0 1-19.88 0"/>'
            '<circle cx="12" cy="12" r="3"/>', False),
    # Khóa đồng bộ (Sync Lock) trên đầu track: 2 mắt xích nối nhau
    "sync_lock": ('<path d="M9 17H7A5 5 0 0 1 7 7h2"/><path d="M15 7h2a5 5 0 1 1 0 10h-2"/><path d="M8 12h8"/>', False),
    "lock": ('<rect width="18" height="11" x="3" y="11" rx="2"/><path d="M7 11V7a5 5 0 0 1 10 0v4"/>', False),
    "history": ('<path d="M3 12a9 9 0 1 0 9-9 9.75 9.75 0 0 0-6.74 2.74L3 8"/><path d="M3 3v5h5M12 7v5l4 2"/>', False),
    "mic": ('<path d="M12 2a3 3 0 0 0-3 3v7a3 3 0 0 0 6 0V5a3 3 0 0 0-3-3Z"/><path d="M19 10v2a7 7 0 0 1-14 0v-2M12 19v3"/>', False),
    "reference": ('<path d="M20.2 6 3 11l-.9-2.4c-.3-1.1.3-2.2 1.3-2.5l13.5-4c1.1-.3 2.2.3 2.5 1.3Z"/><path d="m6.2 5.3 3.1 3.9M12.4 3.4l3.1 4"/>'
                  '<path d="M3 11h18v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2Z"/>', False),
    "beat": ('<path d="M2 13a2 2 0 0 0 2-2V7a2 2 0 0 1 4 0v13a2 2 0 0 0 4 0V4a2 2 0 0 1 4 0v13a2 2 0 0 0 4 0v-4a2 2 0 0 1 2-2"/>', False),
    "wave": ('<path d="M2 10v3M6 6v11M10 3v18M14 8v7M18 5v13M22 10v3"/>', False),
    "person": ('<path d="M19 21v-2a4 4 0 0 0-4-4H9a4 4 0 0 0-4 4v2"/><circle cx="12" cy="7" r="4"/>', False),
    "plus": ('<path d="M5 12h14M12 5v14"/>', False),
    "minus": ('<path d="M5 12h14"/>', False),
    "chevron_down": ('<path d="m6 9 6 6 6-6"/>', False),
    # Source Monitor kiểu Premiere: Đặt In = dấu "{", Đặt Out = dấu "}"
    # Chụp khung hình (Export Frame)
    "camera": ('<path d="M14.5 4h-5L7 7H4a2 2 0 0 0-2 2v9a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2V9a2 2 0 0 0-2-2h-3l-2.5-3z"/>'
               '<circle cx="12" cy="13" r="3.5"/>', False),
    "mark_in": ('<path d="M15 3h-1.5a2 2 0 0 0-2 2v5a2 2 0 0 1-2 2 2 2 0 0 1 2 2v5a2 2 0 0 0 2 2H15"/>', False),
    "mark_out": ('<path d="M9 3h1.5a2 2 0 0 1 2 2v5a2 2 0 0 0 2 2 2 2 0 0 0-2 2v5a2 2 0 0 1-2 2H9"/>', False),
    "more": ('<path d="m6 17 5-5-5-5M13 17l5-5-5-5"/>', False),
    "magnet": ('<path d="M6 3v8a6 6 0 0 0 12 0V3h-4v8a2 2 0 0 1-4 0V3z"/><path d="M6 7h4M14 7h4"/>', False),
    # thả media lên timeline (kiểu Premiere): Ghi đè = mũi tên xuống đè lên khối; Chèn = mũi tên xuống khe giữa 2 khối
    "overwrite": ('<path d="M12 2v9M8.5 7.5 12 11l3.5-3.5"/><rect x="3" y="14" width="18" height="7" rx="1.5"/>', False),
    "insert": ('<path d="M12 2v10M8.5 8.5 12 12l3.5-3.5"/><rect x="2" y="14" width="7" height="7" rx="1.5"/>'
               '<rect x="15" y="14" width="7" height="7" rx="1.5"/>', False),
    "tools": ('<path d="M14.7 6.3a1 1 0 0 0 0 1.4l1.6 1.6a1 1 0 0 0 1.4 0l3.77-3.77a6 6 0 0 1-7.94 7.94l-6.91 6.91a2.12 2.12 0 0 1-3-3'
              'l6.91-6.91a6 6 0 0 1 7.94-7.94l-3.76 3.76z"/>', False),
    "rectangle": ('<rect width="18" height="14" x="3" y="5" rx="1.5"/>', False),
    "ripple": ('<path d="M3 5v14M21 5v14M7 12h10M10 9l-3 3 3 3M14 9l3 3-3 3"/>', False),
    "wand": ('<path d="m21.64 3.64-1.28-1.28a1.21 1.21 0 0 0-1.72 0L2.36 18.64a1.21 1.21 0 0 0 0 1.72l1.28 1.28a1.2 1.2 0 0 0 '
             '1.72 0L21.64 5.36a1.2 1.2 0 0 0 0-1.72"/><path d="m14 7 3 3M5 6v4M19 14v4M10 2v2M7 8H3M21 16h-4M11 3H9"/>', False),
}

# Các trạng thái icon: thường / di chuột (Active) / tắt (Disabled) / đang chọn (On)
STATE = {"normal": "#C3CCD9", "hover": "#FFFFFF", "disabled": "#4C5768", "on": "#4DA6FF"}


def _pixmap(name: str, color: str, accent: str, size: int):
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QColor, QPainter, QPixmap
    pm = QPixmap(size, size)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    spec = SVG.get(name)
    drawn = False
    if spec is not None:
        try:
            from PySide6.QtCore import QByteArray, QRectF
            from PySide6.QtSvg import QSvgRenderer
            body, filled = spec
            attrs = (f'fill="{color}" stroke="none"' if filled else
                     f'fill="none" stroke="{color}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"')
            svg = f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" {attrs}>{body}</svg>'
            r = QSvgRenderer(QByteArray(svg.encode("utf-8")))
            if r.isValid():
                r.render(p, QRectF(0, 0, size, size))
                drawn = True
        except ImportError:          # thiếu QtSvg -> dùng bộ icon vẽ tay cũ bên dưới
            drawn = False
    if not drawn:
        p.scale(size / 64.0, size / 64.0)
        _draw(name, p, QColor(color), QColor(accent))
    p.end()
    return pm


def icon(name: str, color: str | None = None, accent: str = "#168BFF", size: int = 96):
    """QIcon nhiều trạng thái: thường, hover (Active), disabled, đang bật (On).
    Truyền `color` để cố định màu thường (vd. chữ trắng trên nút xanh)."""
    from PySide6.QtGui import QIcon
    key = (name, color, accent, size)
    if key in _CACHE:
        return _CACHE[key]
    ic = QIcon()
    normal = color or STATE["normal"]
    hover = color or STATE["hover"]
    ic.addPixmap(_pixmap(name, normal, accent, size), QIcon.Mode.Normal, QIcon.State.Off)
    ic.addPixmap(_pixmap(name, hover, accent, size), QIcon.Mode.Active, QIcon.State.Off)
    ic.addPixmap(_pixmap(name, STATE["disabled"], STATE["disabled"], size), QIcon.Mode.Disabled, QIcon.State.Off)
    on = color or STATE["on"]
    for mode in (QIcon.Mode.Normal, QIcon.Mode.Active, QIcon.Mode.Selected):
        ic.addPixmap(_pixmap(name, on if mode != QIcon.Mode.Active else (color or "#FFFFFF"), accent, size), mode, QIcon.State.On)
    _CACHE[key] = ic
    return ic


# ------------------------------------------------------------------ logo KLACUT (giữ đúng hình tia chớp chữ Z của file gốc)
# Toạ độ đo từ file logo gốc 8000×8000 (thu về 2000×2000): nửa trên + nửa dưới đối xứng tâm.
LOGO_VIEWBOX = (680, 332, 680, 1336)
LOGO_PARTS = (
    ("M708 340 L1350 986 L690 984 L741 881 L1073 885 Z", "main"),
    ("M708 340 L1177 887 L1073 885 Z", "facet"),
    ("M1330 1659 L688 1014 L1348 1015 L1296 1118 L965 1114 Z", "main"),
    ("M1330 1659 L860 1112 L965 1114 Z", "facet"),
)


def logo_svg(color: str = "#F2F5FA", facet: str = "#B9C6D8") -> str:
    x, y, w, h = LOGO_VIEWBOX
    body = "".join(f'<path d="{d}" fill="{color if k == "main" else facet}"/>' for d, k in LOGO_PARTS)
    return f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{x} {y} {w} {h}">{body}</svg>'


def logo_pixmap(height: int, color: str = "#F2F5FA", facet: str = "#B9C6D8", ratio: float = 1.0):
    """Ảnh logo KLACUT (vector) cao `height` px logic; ratio = devicePixelRatio cho màn DPI cao."""
    from PySide6.QtCore import QByteArray, QRectF, Qt
    from PySide6.QtGui import QPainter, QPixmap
    x, y, w, h = LOGO_VIEWBOX
    width = max(1, round(height * w / h))
    pm = QPixmap(round(width * ratio), round(height * ratio))
    pm.fill(Qt.GlobalColor.transparent)
    try:
        from PySide6.QtSvg import QSvgRenderer
    except ImportError:
        return pm
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    QSvgRenderer(QByteArray(logo_svg(color, facet).encode("utf-8"))).render(p, QRectF(0, 0, pm.width(), pm.height()))
    p.end()
    pm.setDevicePixelRatio(ratio)
    return pm


NAMES = sorted(set(["play", "pause", "prev", "next", "back", "fwd", "import", "export", "undo", "redo", "cut", "trash", "magnet",
                    "fit", "render", "new", "folder", "text", "captions", "music", "wave", "sparkle", "person", "beat", "sticker",
                    "settings", "agent", "history", "film", "image", "library", "plus", "eye", "lock", "speaker", "zoom_in",
                    "zoom_out", "reference"]) | set(SVG))

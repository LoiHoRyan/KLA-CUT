"""Chụp ảnh tab AI MC (Qt offscreen, không mở cửa sổ thật) trên dự án nghiệm thu mới nhất _acceptance/aimc/proj_*."""
from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["KLACUT_FEATURE_AI_REMAKE"] = "1"


def main() -> int:
    out = ROOT / "docs" / "ai-mc"
    proj = sorted((ROOT / "_acceptance" / "aimc").glob("proj_*"))[-1]
    from PySide6.QtGui import QFontDatabase
    from PySide6.QtWidgets import QApplication
    from klacut.gui import app as A
    qa = QApplication.instance() or QApplication(sys.argv)
    fd = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"
    for fn in ("segoeui.ttf", "segoeuib.ttf", "seguisb.ttf", "seguibl.ttf", "seguibli.ttf", "segoeuii.ttf",
               "consola.ttf", "seguisym.ttf", "seguiemj.ttf", "arial.ttf"):
        if (fd / fn).exists():
            QFontDatabase.addApplicationFont(str(fd / fn))
    A.apply_dark(qa)
    win = A.MainWindow(str(proj))
    win.watch.stop()
    win.resize(1920, 1040)
    win.show()
    win.show_right_tab("aimc")
    for _ in range(40):
        qa.processEvents()
    p = win.aimc_panel
    p._update_layout_preview()
    for _ in range(20):
        qa.processEvents()
    win.grab().save(str(out / "ui_aimc_main.png"))
    body = p.main.parentWidget()
    body.resize(max(420, p.width()), body.sizeHint().height())
    for _ in range(10):
        qa.processEvents()
    body.grab().save(str(out / "ui_aimc_panel_full.png"))
    print("ok", proj.name, p.hist.count(), "render trong lịch sử")
    p.release_media()
    win.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())

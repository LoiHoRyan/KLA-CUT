"""Giao diện tối kiểu Premiere / DaVinci: bảng màu, font, stylesheet toàn ứng dụng."""
from __future__ import annotations

C = {
    # Dark Professional UI (bảng màu thiết kế 11/2026)
    "bg0": "#0D1117",        # nền ứng dụng, monitor, timeline
    "bg1": "#151B24",        # panel
    "bg2": "#1C2430",        # màu phụ: ô nhập, header panel, nút
    "bg3": "#243041",        # hover
    "sel": "#14365E",        # nền mục đang chọn
    "line": "#303A48",       # viền
    "text": "#F2F5FA",
    "dim": "#98A3B3",
    "faint": "#5E6A7C",
    "accent": "#168BFF",
    "accent2": "#4DA6FF",
    "warn": "#F5A524",
    "danger": "#F25555",
    "ok": "#35C46E",
    # màu clip trên timeline (giữ nguyên)
    "clip_video": "#3D6FB6", "clip_overlay": "#2E8C8C", "clip_audio": "#3C8D5A", "clip_music": "#3C8D5A",
    "clip_sfx": "#8C9A3C", "clip_text": "#B07A2E", "clip_mg": "#A84F8F", "clip_caption": "#7656C2",
    "clip_fx": "#6B5BD6", "clip_sticker": "#C2662E",
}

FONT_UI = "Segoe UI"
FONT_MONO = "Consolas"

QSS = """
* {{ font-family: "{ui}"; font-size: 9pt; color: {text}; }}
QMainWindow, QDialog {{ background: {bg1}; }}
QMainWindow > QWidget {{ background: {bg0}; }}
QWidget {{ background: {bg1}; }}
QWidget#appBg, QWidget#header, QToolBar#catBar, QSplitter#mainSplit, QSplitter#topSplit {{ background: {bg0}; }}
QWidget#monitor, QWidget#timelinePanel QWidget#tlCanvas {{ background: {bg0}; }}
QLabel {{ background: transparent; }}
QFrame#card {{ background: {bg1}; border: 1px solid {line}; border-radius: 8px; }}
QFrame#card > QWidget {{ background: transparent; }}
QLabel#panelTitle {{ color: {text}; font-size: 9pt; font-weight: 600; padding: 4px 4px; }}
QLabel#section {{ color: {accent2}; font-size: 8.5pt; font-weight: 700; padding: 10px 0 2px 0;
                  border-bottom: 1px solid {line}; }}
QLabel#timecode {{ font-family: "{mono}"; font-size: 14pt; color: {accent2}; padding: 0 4px; }}
QLabel#timecodeDim {{ font-family: "{mono}"; font-size: 10.5pt; color: {dim}; padding: 0 4px; }}
QLabel#hint {{ color: {faint}; }}
QLabel#headDim {{ color: {dim}; }}
QLabel#saveOk {{ color: {ok}; }}
QFrame#vsep {{ background: {line}; max-width: 1px; min-width: 1px; margin: 9px 4px; }}
QMenuBar {{ background: {bg0}; border-bottom: 1px solid {line}; padding: 2px; }}
QMenuBar::item {{ background: transparent; padding: 5px 10px; border-radius: 4px; }}
QMenuBar::item:selected {{ background: {bg3}; }}
QMenu {{ background: {bg2}; border: 1px solid {line}; padding: 4px; border-radius: 6px; }}
QMenu::item {{ padding: 6px 28px 6px 24px; border-radius: 4px; background: transparent; }}
QMenu::item:selected {{ background: {accent}; color: white; }}
QMenu::item:disabled {{ color: {faint}; }}
QMenu::separator {{ height: 1px; background: {line}; margin: 4px 8px; }}
QToolBar {{ background: {bg1}; border: none; spacing: 2px; padding: 2px 4px; }}
QToolBar::separator {{ width: 1px; background: {line}; margin: 6px 6px; }}
QToolBar#catBar {{ border-bottom: 1px solid {line}; padding: 4px 8px; spacing: 4px; }}
QToolBar#catBar QToolButton {{ min-width: 64px; padding: 4px 8px; border-radius: 8px; color: {dim}; font-size: 8.5pt; }}
QToolBar#catBar QToolButton:hover {{ background: {bg2}; color: {text}; border-color: {line}; }}
QToolBar#catBar QToolButton:checked {{ background: {sel}; color: white; border: 1px solid {accent}; }}
QToolBar#tlBar {{ background: {bg1}; border-bottom: 1px solid {line}; padding: 1px 6px; }}
QToolBar#tlBar QToolButton {{ padding: 3px 6px; color: {dim}; }}
QToolBar#tlBar QToolButton:hover {{ color: {text}; }}
QToolBar#tlBar QToolButton:checked {{ color: white; }}
QToolButton {{ background: transparent; border: 1px solid transparent; border-radius: 6px; padding: 5px; }}
QToolButton:hover {{ background: {bg3}; border-color: {line}; }}
QToolButton:pressed, QToolButton:checked {{ background: {sel}; border-color: {accent}; }}
QToolButton:disabled {{ color: {faint}; }}
QToolButton::menu-indicator {{ image: none; width: 0; }}
QToolButton#headBtn {{ padding: 4px 8px; font-weight: 600; }}
QPushButton {{ background: {bg2}; border: 1px solid {line}; border-radius: 6px; padding: 6px 12px; }}
QPushButton:hover {{ background: {bg3}; border-color: #3E4A5C; }}
QPushButton:pressed {{ background: {sel}; }}
QPushButton:disabled {{ color: {faint}; background: {bg1}; }}
QPushButton#primary {{ background: {accent}; border-color: {accent}; color: white; font-weight: 600; }}
QPushButton#primary:hover {{ background: {accent2}; border-color: {accent2}; }}
QPushButton#primary:disabled {{ background: #1A3A5E; border-color: #1A3A5E; color: #8FA6C2; }}
QPushButton#export {{ background: {accent}; border: 1px solid {accent}; color: white; font-weight: 700; font-size: 11pt;
                      padding: 8px 20px; border-radius: 8px; }}
QPushButton#export:hover {{ background: {accent2}; border-color: {accent2}; }}
QPushButton#exportTo {{ background: {bg2}; border: 1px solid {line}; color: {text}; font-weight: 700; font-size: 11pt;
                        padding: 8px 20px; border-radius: 8px; }}
QPushButton#exportTo:hover {{ border-color: {accent}; }}
QPushButton#filterBtn {{ background: transparent; border: none; text-align: left; padding: 7px 10px; color: {dim}; }}
QPushButton#filterBtn:hover {{ background: {bg2}; color: {text}; }}
QPushButton#filterBtn:checked {{ background: {sel}; color: white; }}
QPushButton#flat {{ background: transparent; border: none; padding: 4px; }}
QPushButton#flat:hover {{ background: {bg3}; }}
QLineEdit, QPlainTextEdit, QTextBrowser, QSpinBox, QDoubleSpinBox, QComboBox {{
    background: {bg0}; border: 1px solid {line}; border-radius: 6px; padding: 4px 6px;
    selection-background-color: {accent}; }}
QLineEdit:focus, QPlainTextEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus {{ border-color: {accent}; }}
QLineEdit:disabled, QComboBox:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled {{ color: {faint}; }}
QLineEdit#search {{ background: {bg2}; border-radius: 8px; padding: 5px 8px; }}
QComboBox#headCombo {{ background: {bg2}; border-radius: 6px; padding: 4px 8px; min-width: 120px; }}
QComboBox::drop-down {{ border: none; width: 18px; }}
QComboBox QAbstractItemView {{ background: {bg2}; border: 1px solid {line}; selection-background-color: {accent}; }}
QSpinBox::up-button, QDoubleSpinBox::up-button, QSpinBox::down-button, QDoubleSpinBox::down-button {{ width: 14px; border: none; }}
QCheckBox {{ background: transparent; }}
QCheckBox::indicator {{ width: 15px; height: 15px; border: 1px solid #4A5566; border-radius: 3px; background: {bg0}; }}
QCheckBox::indicator:checked {{ background: {accent}; border-color: {accent}; }}
QCheckBox::indicator:disabled {{ background: {bg2}; border-color: {line}; }}
QGroupBox {{ border: 1px solid {line}; border-radius: 8px; margin-top: 14px; padding-top: 8px; font-weight: 600; }}
QGroupBox::title {{ subcontrol-origin: margin; left: 10px; padding: 0 4px; color: {text}; }}
QSlider {{ background: transparent; }}
QSlider::groove:horizontal {{ height: 4px; background: {line}; border-radius: 2px; }}
QSlider::sub-page:horizontal {{ background: {accent}; border-radius: 2px; }}
QSlider::handle:horizontal {{ width: 12px; height: 12px; margin: -5px 0; border-radius: 6px; background: #F2F5FA; }}
QSlider::handle:horizontal:hover {{ background: white; border: 2px solid {accent}; }}
QTabWidget::pane {{ border: none; border-top: 1px solid {line}; background: transparent; }}
QTabBar {{ background: transparent; }}
QTabBar::tab {{ background: transparent; color: {dim}; padding: 8px 10px; border: none; border-bottom: 2px solid transparent; }}
QTabBar::tab:hover {{ color: {text}; }}
QTabBar::tab:selected {{ color: white; border-bottom: 2px solid {accent}; }}
QTabBar::tab:disabled {{ color: {faint}; }}
QTabWidget#inspectorTabs QTabBar::tab {{ padding: 8px 5px; font-size: 8.5pt; }}
QTabBar QToolButton {{ background: {bg2}; border: 1px solid {line}; }}
QListWidget {{ background: transparent; border: none; outline: none; }}
QListWidget::item {{ border-radius: 6px; padding: 4px; }}
QListWidget::item:hover {{ background: {bg3}; }}
QListWidget::item:selected {{ background: {sel}; border: 1px solid {accent}; }}
QListWidget#dropList {{ background: {bg0}; border: 1px dashed #3E4A5C; border-radius: 8px; min-height: 110px; }}
QFrame#dropZone {{ background: {bg0}; border: 1px dashed #3E4A5C; border-radius: 8px; }}
QFrame#dropZone[hot="true"] {{ border: 1px dashed {accent}; background: #0F1E31; }}
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 0; }}
QScrollBar::handle:vertical {{ background: #364152; border-radius: 4px; min-height: 30px; margin: 2px; }}
QScrollBar::handle:vertical:hover, QScrollBar::handle:horizontal:hover {{ background: #46546A; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; }}
QScrollBar::handle:horizontal {{ background: #364152; border-radius: 4px; min-width: 30px; margin: 2px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
QSplitter {{ background: {bg0}; }}
QSplitter::handle {{ background: {bg0}; }}
QSplitter::handle:horizontal {{ width: 6px; }}
QSplitter::handle:vertical {{ height: 6px; }}
QSplitter::handle:hover {{ background: {accent}; }}
QStatusBar {{ background: {bg0}; border-top: 1px solid {line}; color: {dim}; }}
QStatusBar::item {{ border: none; }}
QStatusBar QLabel {{ color: {dim}; padding: 0 6px; }}
QLabel#stVal {{ color: {text}; }}
QLabel#stOk {{ color: {ok}; }}
QProgressBar {{ background: {bg0}; border: 1px solid {line}; border-radius: 4px; height: 12px; text-align: center; color: white; }}
QProgressBar::chunk {{ background: {accent}; border-radius: 3px; }}
QToolTip {{ background: {bg2}; color: {text}; border: 1px solid {line}; padding: 5px; border-radius: 4px; }}
QScrollArea {{ border: none; background: transparent; }}
QScrollArea > QWidget > QWidget {{ background: transparent; }}
QFrame#panel {{ background: {bg1}; border: 1px solid {line}; border-radius: 6px; }}
QFrame#panelHeader {{ background: transparent; border-bottom: 1px solid {line}; }}
QListWidget#searchPop {{ background: {bg2}; border: 1px solid {line}; border-radius: 6px; padding: 4px; }}
QListWidget#searchPop::item {{ padding: 6px 8px; }}
QListWidget#searchPop::item:selected {{ background: {accent}; border: none; color: white; }}
"""

# Chữ "KLACUT" ở header: kiểu chữ nghiêng đậm như chữ KLACUT trong khung xem trước của ảnh mẫu
WORDMARK_FONTS = ["Segoe UI Black", "Arial Black", "Segoe UI"]


def stylesheet() -> str:
    return QSS.format(ui=FONT_UI, mono=FONT_MONO, **C)


def apply(app) -> None:
    from PySide6.QtGui import QColor, QFont, QPalette
    app.setStyle("Fusion")
    pal = QPalette()
    roles = {
        QPalette.ColorRole.Window: C["bg1"], QPalette.ColorRole.WindowText: C["text"],
        QPalette.ColorRole.Base: C["bg0"], QPalette.ColorRole.AlternateBase: C["bg2"],
        QPalette.ColorRole.Text: C["text"], QPalette.ColorRole.Button: C["bg2"],
        QPalette.ColorRole.ButtonText: C["text"], QPalette.ColorRole.Highlight: C["accent"],
        QPalette.ColorRole.HighlightedText: "#FFFFFF", QPalette.ColorRole.ToolTipBase: C["bg2"],
        QPalette.ColorRole.ToolTipText: C["text"], QPalette.ColorRole.PlaceholderText: C["faint"],
    }
    for role, col in roles.items():
        pal.setColor(role, QColor(col))
    app.setPalette(pal)
    f = QFont(FONT_UI)
    f.setPointSizeF(9)
    app.setFont(f)
    app.setStyleSheet(stylesheet())

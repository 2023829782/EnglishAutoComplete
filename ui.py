import os
import ctypes
from ctypes import wintypes
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout,
                               QLabel, QPushButton, QComboBox, QCheckBox,
                               QFileDialog, QSlider, QTabWidget, QSizePolicy,
                               QScrollArea, QMessageBox, QApplication)
from PySide6.QtCore import Qt, Signal, QTimer
from PySide6.QtGui import QFont, QCursor

from core import (LANG_DICT, DEFAULT_CONFIG, resolve_path, make_portable_path,
                  save_json, load_json, CONFIG_FILE, DATA_DIR, CaretWorker,
                  BASE_DIR, set_autostart, normalize_config)

DEFAULT_STYLE = "win11"
STYLE_PRESETS = {
    "win11": {
        "base": "QWidget { background-color: #F9F9F9; border: 1px solid #E5E5E5; border-radius: 6px; } QLabel { color: #333333; padding: 4px 10px; }",
        "margins": (6, 4, 6, 4), "spacing": 10,
        "hl_bg": "#F0F0F0", "hl_text": "#0067C0", "hl_radius": "4px", "text": "#333333",
    },
    "win10_old": {
        "base": "QWidget { background-color: #FFFFFF; border: 1px solid #CCCCCC; border-radius: 0px; } QLabel { color: #000000; padding: 4px 8px; }",
        "margins": (4, 4, 4, 4), "spacing": 10,
        "hl_bg": "#0078D7", "hl_text": "#FFFFFF", "hl_radius": "0px", "text": "#000000",
    },
    "win10_new": {
        "base": "QWidget { background-color: #F1F2F2; border: 1px solid #E5E5E5; border-radius: 4px; } QLabel { color: #333333; padding: 4px 8px; }",
        "margins": (4, 4, 4, 4), "spacing": 10,
        "hl_bg": "#A6D8FF", "hl_text": "#000000", "hl_radius": "2px", "text": "#333333",
    },
    "dark": {
        "base": "QWidget { background-color: #202020; border: 1px solid #333333; border-radius: 4px; } QLabel { color: #E0E0E0; padding: 4px 8px; }",
        "margins": (4, 4, 4, 4), "spacing": 10,
        "hl_bg": "#0078D4", "hl_text": "#FFFFFF", "hl_radius": "2px", "text": "#E0E0E0",
    },
    "minimal": {
        "base": "QWidget { background-color: #FFFFFF; border: 1px solid #E0E0E0; border-radius: 8px; } QLabel { color: #666666; padding: 4px 10px; }",
        "margins": (6, 4, 6, 4), "spacing": 12,
        "hl_bg": "#F0F0F0", "hl_text": "#000000", "hl_radius": "4px", "text": "#666666",
    },
    "green": {
        "base": "QWidget { background-color: #CCE8CF; border: 1px solid #B3D8B6; border-radius: 4px; } QLabel { color: #1A331C; padding: 4px 8px; }",
        "margins": (4, 4, 4, 4), "spacing": 10,
        "hl_bg": "#5B8C61", "hl_text": "#FFFFFF", "hl_radius": "2px", "text": "#1A331C",
    },
}

def get_style(name):
    return STYLE_PRESETS.get(name, STYLE_PRESETS[DEFAULT_STYLE])


class ClickableLabel(QLabel):
    clicked = Signal()
    entered = Signal()
    left = Signal()

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.clicked.emit()
        super().mousePressEvent(event)

    def enterEvent(self, event):
        self.entered.emit()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self.left.emit()
        super().leaveEvent(event)

    def mouseMoveEvent(self, event):
        self.entered.emit()
        super().mouseMoveEvent(event)


class CandidateWindow(QWidget):
    word_selected = Signal(str, str)
    highlight_changed = Signal(int)

    def __init__(self, engine):
        super().__init__()
        self.engine = engine
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.layout = QHBoxLayout(self)

        self.labels = []
        self.display_list = []
        self.highlight_index = 0

        for i in range(9):
            label = ClickableLabel()
            label.setMouseTracking(True)
            label.clicked.connect(lambda idx=i: self.on_mouse_click(idx))
            label.entered.connect(lambda idx=i: self.on_hover(idx))
            self.layout.addWidget(label)
            label.hide()
            self.labels.append(label)

        self.apply_style()
        self.hide()

        self.caret_worker = CaretWorker()
        self.caret_worker.caret_ready.connect(self._on_caret_ready)
        self.caret_worker.start()

    def on_mouse_click(self, index):
        if index < len(self.display_list):
            word = self.display_list[index]
            self.word_selected.emit(word, "__MOUSE__")

    def on_hover(self, index):
        if not self.isVisible() or index >= len(self.display_list):
            return
        if self.highlight_index != index:
            self.highlight_index = index
            self.refresh_labels_style()
            self.highlight_changed.emit(index)

    def leaveEvent(self, event):
        if self.isVisible() and self.highlight_index != 0:
            self.highlight_index = 0
            self.refresh_labels_style()
            self.highlight_changed.emit(0)
        super().leaveEvent(event)

    def _update_hover_from_mouse(self):
        if not self.isVisible():
            return
        try:
            global_pos = QCursor.pos()
            found_index = -1
            for i in range(len(self.display_list)):
                if i >= len(self.labels):
                    break
                label = self.labels[i]
                if not label.isVisible():
                    continue
                local = label.mapFromGlobal(global_pos)
                if label.rect().contains(local):
                    found_index = i
                    break
            target = found_index if found_index >= 0 else 0
            if self.highlight_index != target:
                self.highlight_index = target
                self.refresh_labels_style()
                self.highlight_changed.emit(target)
        except Exception:
            pass

    def apply_style(self):
        preset = get_style(self.engine.config.get("ui_style", DEFAULT_STYLE))
        font_size = self.engine.config.get("font_size", 12)

        left, top, right, bottom = preset["margins"]
        self.layout.setContentsMargins(left, top, right, bottom)
        self.layout.setSpacing(preset["spacing"])
        self.setStyleSheet(preset["base"])

        f = QFont()
        f.setFamilies(["Microsoft YaHei", "Segoe UI", "Arial"])
        f.setPointSize(font_size)
        for label in self.labels:
            label.setFont(f)

        self.refresh_labels_style()

    def refresh_labels_style(self):
        preset = get_style(self.engine.config.get("ui_style", DEFAULT_STYLE))
        for i in range(len(self.display_list)):
            if i == self.highlight_index:
                self.labels[i].setStyleSheet(
                    f"background-color: {preset['hl_bg']}; color: {preset['hl_text']}; "
                    f"border-radius: {preset['hl_radius']}; padding: 4px 8px;")
            else:
                self.labels[i].setStyleSheet(
                    f"background-color: transparent; border: none; color: {preset['text']}; padding: 4px 8px;")

    def update_candidates(self, results, page=0, max_res=5):
        if not results:
            self.hide(); return

        self.current_results = results
        start_idx = page * max_res
        self.display_list = results[start_idx : start_idx + max_res]
        self.highlight_index = 0
        self.highlight_changed.emit(0)

        for i in range(9):
            if i < len(self.display_list):
                self.labels[i].setText(f"{i+1}. {self.display_list[i]}")
                self.labels[i].show()
            else:
                self.labels[i].hide()

        self.refresh_labels_style()
        self.adjustSize()

        was_visible = self.isVisible()
        if not was_visible:
            self.show()
            self._on_caret_ready(-1, -1)

        self.caret_worker.request()

        if was_visible:
            self._update_hover_from_mouse()

        QTimer.singleShot(30, self._update_hover_from_mouse)

    def _find_screen_for_physical_pos(self, x, y):
        try:
            for scr in QApplication.screens():
                r = scr.devicePixelRatio() or 1.0
                g = scr.geometry()
                phys_l = int(g.left() * r)
                phys_t = int(g.top() * r)
                phys_r = int((g.left() + g.width()) * r)
                phys_b = int((g.top() + g.height()) * r)
                if phys_l <= x < phys_r and phys_t <= y < phys_b:
                    return scr
        except Exception:
            pass
        return None

    def _on_caret_ready(self, x, y):
        if not self.isVisible(): return

        if x == -1 and y == -1:
            try:
                pt = wintypes.POINT()
                ctypes.windll.user32.GetCursorPos(ctypes.byref(pt))
                x = pt.x
                y = pt.y
            except Exception:
                return

        target_screen = self._find_screen_for_physical_pos(x, y)
        if not target_screen:
            target_screen = self.screen() or QApplication.primaryScreen()

        ratio = target_screen.devicePixelRatio() or 1.0
        lx = int(x / ratio)
        ly = int(y / ratio)

        geo = target_screen.availableGeometry()

        if lx + self.width() > geo.right():
            lx = geo.right() - self.width() + 1
        if lx < geo.left():
            lx = geo.left()

        if ly + self.height() > geo.bottom():
            ly = ly - self.height() - 20
            if ly < geo.top():
                ly = geo.bottom() - self.height() + 1
        else:
            ly += 8

        if abs(self.pos().x() - lx) > 2 or abs(self.pos().y() - ly) > 2:
            self.move(lx, ly)

        QTimer.singleShot(30, self._update_hover_from_mouse)

    def closeEvent(self, event):
        self.caret_worker.stop()
        super().closeEvent(event)


class SettingsWindow(QWidget):
    def __init__(self, engine, candidate_ui):
        super().__init__()
        self.engine = engine
        self.candidate_ui = candidate_ui
        self.setMinimumSize(620, 620)
        self.resize(660, 700)
        self.init_ui()
        self.apply_language()

        self.setStyleSheet("""
            QWidget { font-family: "Microsoft YaHei", "Segoe UI", sans-serif; font-size: 13px; color: #333333; background-color: #F9F9F9; }
            QTabWidget::pane { border: 1px solid #E5E5E5; border-radius: 6px; background-color: #FFFFFF; top: -1px; }
            QTabBar::tab { background-color: #F0F0F0; border: 1px solid #E5E5E5; padding: 8px 18px; border-top-left-radius: 6px; border-top-right-radius: 6px; margin-right: 2px; }
            QTabBar::tab:selected { background-color: #FFFFFF; border-bottom-color: #FFFFFF; color: #0078D4; font-weight: bold; }
            QTabBar::tab:hover:!selected { background-color: #E5F1FB; }
            QPushButton { background-color: #FFFFFF; border: 1px solid #CCCCCC; border-radius: 4px; padding: 6px 16px; min-width: 60px; }
            QPushButton:hover { background-color: #F0F8FF; border-color: #0078D4; }
            QPushButton:pressed { background-color: #E0F0FF; }
            QComboBox, QLineEdit, QTextEdit { border: 1px solid #CCCCCC; border-radius: 4px; padding: 4px; background-color: #FFFFFF; }
            QComboBox:hover, QTextEdit:hover { border-color: #0078D4; }
            QCheckBox { spacing: 8px; }
            QSlider::groove:horizontal { height: 4px; background: #CCCCCC; border-radius: 2px; }
            QSlider::handle:horizontal { background: #0078D4; width: 16px; height: 16px; margin: -6px 0; border-radius: 8px; }
            QSlider::handle:horizontal:hover { background: #005A9E; }
        """)

    def init_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(15, 15, 15, 15)
        self.tabs = QTabWidget()

        self.w_gen = QWidget(); l_gen = QVBoxLayout(self.w_gen)
        l_gen.setSpacing(12); l_gen.setContentsMargins(20, 20, 20, 20)

        self.hl_lang = QHBoxLayout()
        self.lbl_lang = QLabel()
        self.combo_lang = QComboBox(); self.combo_lang.addItems(["中文", "English"])
        self.combo_lang.setCurrentIndex(0 if self.engine.config["lang"] == "zh" else 1)
        self.combo_lang.currentIndexChanged.connect(self.change_lang_preview)
        self.hl_lang.addWidget(self.lbl_lang); self.hl_lang.addWidget(self.combo_lang); self.hl_lang.addStretch()
        l_gen.addLayout(self.hl_lang)

        self.check_autostart = QCheckBox(); self.check_autostart.setChecked(self.engine.config["autostart"]); l_gen.addWidget(self.check_autostart)

        self.hl_delay = QHBoxLayout(); self.lbl_delay = QLabel()
        self.slider_delay = QSlider(Qt.Horizontal); self.slider_delay.setRange(0, 500); self.slider_delay.setValue(self.engine.config["trigger_delay"])
        self.hl_delay.addWidget(self.lbl_delay); self.hl_delay.addWidget(self.slider_delay); l_gen.addLayout(self.hl_delay)

        self.hl_len = QHBoxLayout(); self.lbl_min_len = QLabel()
        self.combo_min_len = QComboBox(); self.combo_min_len.addItems([str(i) for i in range(1, 6)]); self.combo_min_len.setCurrentText(str(self.engine.config["show_length"]))
        self.lbl_max_res = QLabel()
        self.combo_max_res = QComboBox()
        self.combo_max_res.addItems([str(i) for i in range(1, 10)])
        self.combo_max_res.setCurrentText(str(self.engine.config["max_results"]))
        self.hl_len.addWidget(self.lbl_min_len); self.hl_len.addWidget(self.combo_min_len)
        self.hl_len.addWidget(self.lbl_max_res); self.hl_len.addWidget(self.combo_max_res); l_gen.addLayout(self.hl_len)

        self.check_space = QCheckBox(); self.check_space.setChecked(self.engine.config["add_space"]); l_gen.addWidget(self.check_space)
        self.check_fuzzy = QCheckBox(); self.check_fuzzy.setChecked(self.engine.config["fuzzy_match"]); l_gen.addWidget(self.check_fuzzy)
        self.check_block_short = QCheckBox(); self.check_block_short.setChecked(self.engine.config.get("block_short_words", True)); l_gen.addWidget(self.check_block_short)
        self.check_undo = QCheckBox(); self.check_undo.setChecked(self.engine.config["undo_cap"]); l_gen.addWidget(self.check_undo)
        self.check_ime = QCheckBox(); self.check_ime.setChecked(self.engine.config.get("skip_ime", True)); l_gen.addWidget(self.check_ime)
        l_gen.addStretch()

        self.w_ui = QWidget(); l_ui = QVBoxLayout(self.w_ui)
        l_ui.setSpacing(12); l_ui.setContentsMargins(20, 20, 20, 20)

        self.hl_style = QHBoxLayout(); self.lbl_style = QLabel()
        self.combo_style = QComboBox()
        self.combo_style.addItem("Windows 11", "win11")
        self.combo_style.addItem("Win10 旧版", "win10_old")
        self.combo_style.addItem("Win10 新版", "win10_new")
        self.combo_style.addItem("暗黑模式", "dark")
        self.combo_style.addItem("极简白", "minimal")
        self.combo_style.addItem("护眼绿", "green")
        for i in range(self.combo_style.count()):
            if self.combo_style.itemData(i) == self.engine.config["ui_style"]: self.combo_style.setCurrentIndex(i)
        self.hl_style.addWidget(self.lbl_style); self.hl_style.addWidget(self.combo_style); l_ui.addLayout(self.hl_style)

        self.lbl_preview = QLabel()
        l_ui.addWidget(self.lbl_preview)

        self.preview_scroll = QScrollArea()
        self.preview_scroll.setWidgetResizable(True)
        self.preview_scroll.setFixedHeight(100)
        self.preview_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.preview_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.preview_scroll.setStyleSheet("QScrollArea { border: none; background: transparent; }")

        self.preview_box = QWidget()
        self.preview_layout = QHBoxLayout(self.preview_box)
        self.preview_layout.setContentsMargins(10, 10, 10, 10)
        self.preview_layout.setSpacing(15)
        self.preview_labels = [QLabel(f"{i+1}. exam") for i in range(5)]
        for lab in self.preview_labels:
            lab.setSizePolicy(QSizePolicy.Minimum, QSizePolicy.Minimum)
            self.preview_layout.addWidget(lab)
        self.preview_scroll.setWidget(self.preview_box)
        l_ui.addWidget(self.preview_scroll)

        self.hl_font = QHBoxLayout(); self.lbl_font = QLabel()
        self.slider_font = QSlider(Qt.Horizontal); self.slider_font.setRange(8, 24); self.slider_font.setValue(self.engine.config["font_size"])
        self.slider_font.valueChanged.connect(self.update_preview)
        self.hl_font.addWidget(self.lbl_font); self.hl_font.addWidget(self.slider_font); l_ui.addLayout(self.hl_font)
        l_ui.addStretch()
        self.combo_style.currentIndexChanged.connect(self.update_preview)

        self.w_dict = QWidget(); l_dict = QVBoxLayout(self.w_dict)
        l_dict.setSpacing(12); l_dict.setContentsMargins(20, 20, 20, 20)

        self.hl_dict1 = QHBoxLayout()
        self.lbl_dict = QLabel()
        self.btn_change_dict = QPushButton()
        self.btn_change_dict.clicked.connect(self.change_dict)
        self.hl_dict1.addWidget(self.lbl_dict); self.hl_dict1.addWidget(self.btn_change_dict); l_dict.addLayout(self.hl_dict1)

        self.hl_dict2 = QHBoxLayout()
        self.btn_import = QPushButton(); self.btn_import.clicked.connect(self.import_profile)
        self.btn_export = QPushButton(); self.btn_export.clicked.connect(self.export_profile)
        self.hl_dict2.addWidget(self.btn_import); self.hl_dict2.addWidget(self.btn_export); l_dict.addLayout(self.hl_dict2)

        self.check_learn = QCheckBox(); self.check_learn.setChecked(self.engine.config["enable_learn"]); l_dict.addWidget(self.check_learn)
        self.lbl_learn_tip = QLabel(); self.lbl_learn_tip.setStyleSheet("color: #888888; font-size: 12px;"); l_dict.addWidget(self.lbl_learn_tip)
        l_dict.addStretch()

        self.w_priv = QWidget(); l_priv = QVBoxLayout(self.w_priv)
        l_priv.setSpacing(12); l_priv.setContentsMargins(20, 20, 20, 20)
        self.check_pwd = QCheckBox(); self.check_pwd.setChecked(self.engine.config["disable_password"]); l_priv.addWidget(self.check_pwd)
        l_priv.addStretch()

        self.tabs.addTab(self.w_gen, "")
        self.tabs.addTab(self.w_ui, "")
        self.tabs.addTab(self.w_dict, "")
        self.tabs.addTab(self.w_priv, "")
        layout.addWidget(self.tabs)

        btn_layout = QHBoxLayout()
        btn_layout.setContentsMargins(0, 10, 0, 0)
        self.btn_reset = QPushButton()
        self.btn_reset.clicked.connect(self.restore_defaults)
        self.btn_reset.setStyleSheet("QPushButton { color: #D83B01; border-color: #FFB900; } QPushButton:hover { background-color: #FFF4CE; }")
        self.btn_save = QPushButton()
        self.btn_save.setStyleSheet("QPushButton { background-color: #0078D4; color: white; border: none; font-weight: bold; } QPushButton:hover { background-color: #106EBE; } QPushButton:pressed { background-color: #005A9E; }")
        self.btn_save.clicked.connect(self.save_all)
        btn_layout.addWidget(self.btn_reset)
        btn_layout.addStretch()
        btn_layout.addWidget(self.btn_save)
        layout.addLayout(btn_layout)

        self.update_preview()

    def apply_language(self):
        lang = self.engine.config.get("lang", "zh")
        t = LANG_DICT.get(lang, LANG_DICT["zh"])
        self.setWindowTitle(t["title"])
        self.tabs.setTabText(0, t["tab_gen"]); self.tabs.setTabText(1, t["tab_ui"])
        self.tabs.setTabText(2, t["tab_dict"]); self.tabs.setTabText(3, t["tab_priv"])
        self.lbl_lang.setText(t["lang"])
        self.check_autostart.setText(t["autostart"])
        self.lbl_delay.setText(t["delay"])
        self.lbl_min_len.setText(t["min_len"])
        self.lbl_max_res.setText(t["max_res"])
        self.check_space.setText(t["add_space"])
        self.check_fuzzy.setText(t["fuzzy"])
        self.check_block_short.setText(t.get("block_short", "过滤掉长度 ≤2 的词"))
        self.check_undo.setText(t["undo_cap"])
        self.check_ime.setText(t["skip_ime"])
        self.lbl_style.setText(t["ui_style"])
        self.lbl_font.setText(t["font_size"])
        self.lbl_preview.setText(t["preview"])
        self.lbl_dict.setText(f"{t['dict_path']} {os.path.basename(resolve_path(self.engine.config['dict_path']))}")
        self.btn_change_dict.setText(t["change_dict"])
        self.btn_import.setText(t["import_prof"])
        self.btn_export.setText(t["export_prof"])
        self.check_learn.setText(t["enable_learn"])
        self.lbl_learn_tip.setText(t["learn_tip"])
        self.check_pwd.setText(t["disable_pwd"])
        self.btn_save.setText(t["save_btn"])
        self.btn_reset.setText(t["reset_btn"])

    def change_lang_preview(self):
        self.engine.config["lang"] = "zh" if self.combo_lang.currentIndex() == 0 else "en"
        try:
            save_json(CONFIG_FILE, self.engine.config)
        except Exception as e:
            print(f"[警告] 保存语言设置失败: {e}")
        self.apply_language()

    def update_preview(self):
        preset = get_style(self.combo_style.currentData())
        size = self.slider_font.value()
        self.preview_box.setStyleSheet(preset["base"])

        for i, lab in enumerate(self.preview_labels):
            if i == 0:
                lab.setStyleSheet(
                    f"font-size: {size}px; font-weight: normal; background-color: {preset['hl_bg']}; "
                    f"color: {preset['hl_text']}; border-radius: {preset['hl_radius']}; padding: 4px 8px;")
            else:
                lab.setStyleSheet(
                    f"font-size: {size}px; font-weight: normal; background-color: transparent; "
                    f"border: none; color: {preset['text']}; padding: 4px 8px;")

    def save_all(self):
        cfg = self.engine.config
        cfg["autostart"] = self.check_autostart.isChecked()
        cfg["trigger_delay"] = self.slider_delay.value()
        cfg["show_length"] = int(self.combo_min_len.currentText())
        cfg["max_results"] = int(self.combo_max_res.currentText())
        cfg["add_space"] = self.check_space.isChecked()
        cfg["fuzzy_match"] = self.check_fuzzy.isChecked()
        cfg["block_short_words"] = self.check_block_short.isChecked()
        cfg["undo_cap"] = self.check_undo.isChecked()
        cfg["skip_ime"] = self.check_ime.isChecked()
        cfg["ui_style"] = self.combo_style.currentData()
        cfg["font_size"] = self.slider_font.value()
        cfg["enable_learn"] = self.check_learn.isChecked()
        cfg["disable_password"] = self.check_pwd.isChecked()
        try:
            save_json(CONFIG_FILE, cfg)
        except Exception as e:
            print(f"[警告] 保存配置失败: {e}")
        set_autostart(cfg["autostart"])
        self.engine.reload_dictionary()
        self.candidate_ui.apply_style()
        self.hide()

    def restore_defaults(self):
        old_dict_path = self.engine.config.get("dict_path")
        self.engine.config = DEFAULT_CONFIG.copy()
        if old_dict_path:
            self.engine.config["dict_path"] = old_dict_path

        self.combo_lang.setCurrentIndex(0 if self.engine.config["lang"] == "zh" else 1)
        self.check_autostart.setChecked(self.engine.config["autostart"])
        self.slider_delay.setValue(self.engine.config["trigger_delay"])
        self.combo_min_len.setCurrentText(str(self.engine.config["show_length"]))
        self.combo_max_res.setCurrentText(str(self.engine.config["max_results"]))
        self.check_space.setChecked(self.engine.config["add_space"])
        self.check_fuzzy.setChecked(self.engine.config["fuzzy_match"])
        self.check_block_short.setChecked(self.engine.config["block_short_words"])
        self.check_undo.setChecked(self.engine.config["undo_cap"])
        self.check_ime.setChecked(self.engine.config.get("skip_ime", True))

        for i in range(self.combo_style.count()):
            if self.combo_style.itemData(i) == self.engine.config["ui_style"]:
                self.combo_style.setCurrentIndex(i)
                break
        self.slider_font.setValue(self.engine.config["font_size"])
        self.check_learn.setChecked(self.engine.config["enable_learn"])
        self.check_pwd.setChecked(self.engine.config["disable_password"])

        try:
            set_autostart(self.engine.config["autostart"])
        except Exception as e:
            print(f"[警告] 同步开机自启动失败: {e}")
        try:
            save_json(CONFIG_FILE, self.engine.config)
        except Exception as e:
            print(f"[警告] 保存配置失败: {e}")

        self.update_preview()
        self.apply_language()

    def change_dict(self):
        default_dir = DATA_DIR if os.path.exists(DATA_DIR) else BASE_DIR
        file_path, _ = QFileDialog.getOpenFileName(self, "选择词库文件", default_dir, "Text Files (*.txt);;All Files (*)")
        if file_path:
            self.engine.config["dict_path"] = make_portable_path(file_path)
            self.engine.reload_dictionary()
            self.lbl_dict.setText(f"{LANG_DICT[self.engine.config['lang']]['dict_path']} {os.path.basename(file_path)}")
            try:
                save_json(CONFIG_FILE, self.engine.config)
            except Exception as e:
                print(f"[警告] 保存词库路径失败: {e}")

    def import_profile(self):
        file_path, _ = QFileDialog.getOpenFileName(self, "导入配置与词频", "", "JSON Files (*.json)")
        if file_path:
            try:
                data = load_json(file_path, {})
                if "config" in data:
                    self.engine.config.update(data["config"])
                    save_json(CONFIG_FILE, self.engine.config)
                if "learn_data" in data:
                    self.engine.learn_data = self.engine._normalize_learn(data["learn_data"])
                    self.engine.save_learn()
                QMessageBox.information(self, "成功", "配置和词频导入成功！")
                self.hide()
                self.__init__(self.engine, self.candidate_ui)
            except Exception as e:
                QMessageBox.critical(self, "错误", f"导入失败: {e}")

    def export_profile(self):
        file_path, _ = QFileDialog.getSaveFileName(self, "导出配置与词频", "profile.json", "JSON Files (*.json)")
        if file_path:
            try:
                data = {
                    "config": self.engine.config,
                    "learn_data": self.engine.learn_data
                }
                save_json(file_path, data)
                QMessageBox.information(self, "成功", "配置和词频导出成功！")
            except Exception as e:
                QMessageBox.critical(self, "错误", f"导出失败: {e}")
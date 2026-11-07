import os
import time
import ctypes
from ctypes import wintypes
from PySide6.QtWidgets import QSystemTrayIcon, QMenu, QMessageBox
from PySide6.QtCore import QTimer, Qt
from PySide6.QtGui import QIcon, QPixmap, QPainter, QColor, QFont, QAction

import keyboard

from core import (WordEngine, KeyboardListener, 
                  get_foreground_hwnd, is_ime_active, is_password_field, 
                  get_active_window_info, LANG_DICT, BASE_DIR, is_input_context)

from ui import CandidateWindow, SettingsWindow


class AppController:
    def __init__(self, app):
        self.app = app
        self.engine = WordEngine()
        self.candidate_ui = CandidateWindow(self.engine)
        self.candidate_ui.word_selected.connect(self.handle_mouse_select)
        self.candidate_ui.highlight_changed.connect(self._on_highlight_changed)

        self.listener = KeyboardListener(self.engine)
        self.listener.key_pressed.connect(self.handle_key)
        self.listener.start()

        self.settings_ui = SettingsWindow(self.engine, self.candidate_ui)
        self.tray = QSystemTrayIcon(self.app)

        tray_icon_path = os.path.join(BASE_DIR, "assets", "tray_icon.png")
        if os.path.exists(tray_icon_path):
            self.tray.setIcon(QIcon(tray_icon_path))
        else:
            pixmap = QPixmap(32, 32); pixmap.fill(Qt.transparent)
            painter = QPainter(pixmap); painter.setRenderHint(QPainter.Antialiasing)
            painter.setBrush(QColor("#0067C0")); painter.setPen(Qt.NoPen)
            painter.drawRoundedRect(0, 0, 32, 32, 8, 8)
            painter.setPen(QColor("white")); painter.setFont(QFont("Arial", 16, QFont.Bold))
            painter.drawText(pixmap.rect(), Qt.AlignCenter, "A"); painter.end()
            self.tray.setIcon(QIcon(pixmap))

        self.tray.setToolTip("EnglishAutoComplete")
        self.tray.activated.connect(self.tray_activated)

        self.menu = QMenu()
        self.act_set = QAction("", self.app)
        self.act_set.triggered.connect(self.settings_ui.show)
        self.act_quit = QAction("", self.app)
        self.act_quit.triggered.connect(self.quit_app)
        self.menu.addAction(self.act_set); self.menu.addSeparator(); self.menu.addAction(self.act_quit)
        self.tray.setContextMenu(self.menu)
        self.tray.show()

        self.update_tray_language()

        self.delay_timer = QTimer()
        self.delay_timer.setSingleShot(True)
        self.delay_timer.timeout.connect(self.trigger_search)
        self.pending_word = ""

        self.mouse_timer = QTimer()
        self.mouse_timer.timeout.connect(self.check_mouse_click)
        self.mouse_timer.start(50)
        self.last_mouse_state = 0

        self.learn_timer = QTimer()
        self.learn_timer.setInterval(3000)
        self.learn_timer.timeout.connect(self.engine.flush_learn)
        self.learn_timer.start()

        if getattr(self.engine, "dict_error", None):
            QTimer.singleShot(800, self._show_dict_missing_warning)

    def _show_dict_missing_warning(self):
        lang = self.engine.config.get("lang", "zh")
        if lang == "en":
            title = "Dictionary Missing"
            msg = (f"Dictionary file not found. Auto-completion will be disabled.\n\n"
                   f"{self.engine.dict_error}\n\n"
                   f"Please put '20k.txt' (or 'data/20k.txt') next to the program, "
                   f"or select a dictionary in Settings.")
        else:
            title = "词库缺失"
            msg = (f"未找到词库文件，自动补全功能将不可用。\n\n"
                   f"{self.engine.dict_error}\n\n"
                   f"请把 20k.txt（或 data/20k.txt）放到程序所在目录下，"
                   f"或在设置中重新选择词库。")
        QMessageBox.warning(None, title, msg)

    def _on_highlight_changed(self, idx):
        self.listener.highlight_index = idx

    def tray_activated(self, reason):
        if reason == QSystemTrayIcon.Trigger:
            self.settings_ui.show()
            self.settings_ui.activateWindow()

    def check_mouse_click(self):
        state = ctypes.windll.user32.GetAsyncKeyState(0x01)
        if (state & 0x8000) and not (self.last_mouse_state & 0x8000):
            pt = wintypes.POINT()
            ctypes.windll.user32.GetCursorPos(ctypes.byref(pt))
            if self.candidate_ui.isVisible():
                try:
                    hwnd = int(self.candidate_ui.winId())
                    rect = wintypes.RECT()
                    if ctypes.windll.user32.GetWindowRect(hwnd, ctypes.byref(rect)):
                        if (rect.left - 20 <= pt.x <= rect.right + 20 and
                            rect.top - 20 <= pt.y <= rect.bottom + 20):
                            self.last_mouse_state = state
                            return
                except Exception:
                    pass

            self.listener.current_word = ""
            self.listener.search_prefix = ""
            self.candidate_ui.hide()
            self.listener.visible = False
            self.delay_timer.stop()
            self.pending_word = ""
            self.listener.last_autocorrect = None
            self.listener.suppress_candidates = False
        self.last_mouse_state = state

    def handle_mouse_select(self, word, extra_info):
        self.candidate_ui.hide()
        self.delay_timer.stop()
        self.pending_word = ""

        curr_hwnd = get_foreground_hwnd()
        self.listener.last_hwnd = curr_hwnd

        current_word = self.listener.current_word
        delete_count = len(current_word)

        append_str = ' ' if self.engine.config.get("add_space", True) else ''
        text_to_send = word + append_str

        self.listener.pending_echoes = delete_count + len(text_to_send)
        self.listener.echo_deadline = time.time() + 0.5
        self.listener.is_sending = True

        try:
            for _ in range(delete_count):
                keyboard.send('backspace')
            if text_to_send:
                keyboard.write(text_to_send)
        except Exception as e:
            print(f"[错误] 鼠标上屏失败: {e}")

        self.listener.is_sending = False
        self.engine.record_selection(word.lower())

        self.listener.current_word = ""
        self.listener.visible = False
        self.listener.current_results = []
        self.listener.search_prefix = ""
        self.listener.last_autocorrect = None
        self.listener.suppress_candidates = False

    def update_tray_language(self):
        lang = self.engine.config.get("lang", "zh")
        if getattr(self, "_last_tray_lang", None) == lang:
            return
        self._last_tray_lang = lang
        t = LANG_DICT.get(lang, LANG_DICT["zh"])
        self.act_set.setText(t["menu_set"])
        self.act_quit.setText(t["menu_quit"])

    def handle_key(self, event_type, key, current_word, extra_info):
        if event_type == "select":
            self.candidate_ui.hide()
            self.pending_word = ""

            curr_hwnd = get_foreground_hwnd()
            if curr_hwnd != self.listener.last_hwnd:
                return

            delete_count = len(current_word)
            append_str = extra_info.replace("__KEY__", "")

            if self.engine.config["add_space"] and append_str == "":
                append_str = ' '

            text_to_send = key + append_str

            self.listener.pending_echoes = delete_count + len(text_to_send)
            self.listener.echo_deadline = time.time() + 0.5
            self.listener.is_sending = True

            try:
                for _ in range(delete_count):
                    keyboard.send('backspace')
                if text_to_send:
                    keyboard.write(text_to_send)
            except Exception as e:
                print(f"[错误] 键盘上屏失败: {e}")

            self.listener.is_sending = False
            self.engine.record_selection(key.lower())

        elif event_type == "undo_autocorrect":
            word = key
            append = current_word
            prefix = extra_info
            delete_count = len(word) + len(append)

            self.listener.pending_echoes = delete_count + len(prefix)
            self.listener.echo_deadline = time.time() + 0.5
            self.listener.is_sending = True

            try:
                for _ in range(delete_count):
                    keyboard.send('backspace')
                if prefix:
                    keyboard.write(prefix)
            except Exception as e:
                print(f"[错误] 撤销失败: {e}")

            self.listener.is_sending = False

        elif event_type == "clear_word":
            # Esc 清空：把用户当前打出的所有字符 backspace 掉
            self.candidate_ui.hide()
            self.delay_timer.stop()
            self.pending_word = ""
            try:
                count = int(key)
            except (TypeError, ValueError):
                count = 0
            if count > 0:
                self.listener.pending_echoes = count
                self.listener.echo_deadline = time.time() + 0.5
                self.listener.is_sending = True
                try:
                    for _ in range(count):
                        keyboard.send('backspace')
                except Exception as e:
                    print(f"[错误] 清空输入失败: {e}")
                self.listener.is_sending = False

        elif event_type == "page":
            self.candidate_ui.update_candidates(self.listener.current_results, self.listener.current_page, self.engine.config["max_results"])
        elif event_type == "reset":
            self.candidate_ui.hide()
            self.listener.visible = False
            self.delay_timer.stop()
            self.pending_word = ""
        elif event_type == "update":
            self.pending_word = current_word
            if extra_info == "__IMMEDIATE__":
                self.delay_timer.stop()
                self.trigger_search()
            else:
                self.delay_timer.start(self.engine.config["trigger_delay"])

        self.update_tray_language()

    def trigger_search(self):
        word = self.pending_word

        if not is_input_context():
            self.candidate_ui.hide()
            self.listener.visible = False
            self.listener.search_prefix = ""
            return

        if self.is_excluded():
            self.candidate_ui.hide()
            self.listener.visible = False
            self.listener.search_prefix = ""
            return

        # Enter 后关闭补全期间，用户继续打字不弹候选
        if self.listener.suppress_candidates:
            return

        if len(word) >= self.engine.config["show_length"]:
            results = self.engine.search(word)
            if results:
                self.listener.current_results = results
                self.listener.current_page = 0
                self.listener.visible = True
                self.listener.search_prefix = word
                self.candidate_ui.update_candidates(results, 0, self.engine.config["max_results"])
            else:
                self.candidate_ui.hide()
                self.listener.visible = False
                self.listener.search_prefix = ""
        else:
            self.candidate_ui.hide()
            self.listener.visible = False
            self.listener.search_prefix = ""

    def is_excluded(self):
        if self.engine.config["disable_password"]:
            if is_password_field():
                return True
            _, title = get_active_window_info()
            title_lower = title.lower().strip()
            if len(title_lower) <= 30 and any(w in title_lower for w in ["password", "登录", "密码"]):
                return True
        return False

    def quit_app(self):
        self.learn_timer.stop()
        self.mouse_timer.stop()
        self.delay_timer.stop()
        try:
            self.engine.flush_learn()
        except Exception:
            pass
        try:
            self.listener.stop()
            self.listener.wait(1000)
        except Exception:
            pass
        try:
            self.candidate_ui.caret_worker.stop()
        except Exception:
            pass
        try:
            self.candidate_ui.hide()
        except Exception:
            pass
        self.app.quit()
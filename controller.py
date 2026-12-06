#============controller.py==========
import os
import time
import ctypes
from ctypes import wintypes
from PySide6.QtWidgets import QSystemTrayIcon, QMenu, QMessageBox
from PySide6.QtCore import QTimer, Qt
from PySide6.QtGui import QIcon, QPixmap, QPainter, QColor, QFont, QAction

import keyboard

from core import (WordEngine, KeyboardListener, SearchWorker,
                  get_foreground_hwnd, is_ime_active, is_password_field,
                  get_active_window_info, LANG_DICT, BASE_DIR, is_editable_focus,
                  CONFIG_FILE)

from ui import CandidateWindow, SettingsWindow


class AppController:
    def __init__(self, app):
        self.app = app
        self.paused = False
        self._hotkeys = []
        self.ui_block_autocomplete = False
        self._first_run = not os.path.exists(CONFIG_FILE)

        self.engine = WordEngine()
        self.candidate_ui = CandidateWindow(self.engine)
        self.candidate_ui.word_selected.connect(self.handle_mouse_select)
        self.candidate_ui.highlight_changed.connect(self._on_highlight_changed)

        # 查词放在后台线程，模糊匹配再慢也不会卡住界面（要先建好再启动键盘监听）
        self._search_seq = 0
        self.search_worker = SearchWorker(self.engine)
        self.search_worker.results_ready.connect(self._on_search_results)
        self.search_worker.start()

        self.listener = KeyboardListener(self.engine)
        self.listener.key_pressed.connect(self.handle_key)
        self.listener.start()

        self.settings_ui = SettingsWindow(self.engine, self.candidate_ui, self, first_run=self._first_run)
        self.tray = QSystemTrayIcon(self.app)

        self._set_tray_icon("tray_icon.png")

        self.tray.setToolTip("EnglishAutoComplete")
        self.tray.activated.connect(self.tray_activated)

        self.menu = QMenu()
        self.menu.setStyleSheet("""
            QMenu { background-color: #FFFFFF; border: 1px solid #E5E5E5; border-radius: 6px; padding: 4px; }
            QMenu::item { padding: 8px 24px 8px 12px; border-radius: 4px; color: #333333; }
            QMenu::item:selected { background-color: #F0F0F0; color: #0067C0; }
            QMenu::separator { height: 1px; background: #E5E5E5; margin: 4px 10px; }
        """)
        
        self.act_pause = QAction("", self.app)
        self.act_pause.triggered.connect(self.toggle_pause)
        
        self.act_set = QAction("", self.app)
        self.act_set.triggered.connect(self.settings_ui.show)
        
        self.act_quit = QAction("", self.app)
        self.act_quit.triggered.connect(self.quit_app)
        
        self.menu.addAction(self.act_pause)
        self.menu.addAction(self.act_set)
        self.menu.addAction(self.act_quit)
        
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
        self.learn_timer.timeout.connect(self._flush_pending_data)
        self.learn_timer.start()
        
        self.status_timer = QTimer()
        self.status_timer.setInterval(3000)
        self.status_timer.timeout.connect(self._update_status_ui)
        self.status_timer.start()

        self.register_hotkey(self.engine.config.get("pause_hotkey", ""))

        if self._first_run:
            QTimer.singleShot(200, self._show_first_run)
        else:
            if getattr(self.engine, "dict_error", None):
                QTimer.singleShot(800, self._show_dict_missing_warning)

    def _show_first_run(self):
        self.settings_ui.show()
        self.settings_ui.activateWindow()
        self.settings_ui.raise_()

    def _show_dict_missing_warning(self):
        t = LANG_DICT.get(self.engine.config.get("lang", "zh"), LANG_DICT["zh"])
        QMessageBox.warning(None, t["dict_missing_title"],
                            t["dict_missing_msg"].format(err=self.engine.dict_error))

    def _on_highlight_changed(self, idx):
        self.listener.highlight_index = idx

    def tray_activated(self, reason):
        if reason == QSystemTrayIcon.Trigger:
            self.settings_ui.show()
            self.settings_ui.activateWindow()

    def _apply_case(self, word):
        """候选的显示写法：先按词表强制大小写，再套智能大写。"""
        if not word:
            return word
        cfg = self.engine.config
        if cfg.get("force_case", True):
            canon = self.engine.case_map.get(word.lower())
            if canon:
                return canon
        if cfg.get("smart_case", False):
            state = self.listener.case_state
            if state == "upper":
                return word.upper()
            if state == "title":
                return word[0].upper() + word[1:].lower()
            return word.lower()
        return word.lower()

    def _replay(self, delete_count, text=""):
        """模拟“删掉 delete_count 个字符 + 写回 text”。

        退格是真按键，先登记进“待匹配队列”，钩子会放行且不记账；
        text 用 Unicode 写入（不走按键，钩子看不到），所以完全不用等，没有任何延迟。
        """
        tokens = ["backspace"] * max(0, int(delete_count))
        self.listener.expect_echo(tokens)
        try:
            for _ in range(max(0, int(delete_count))):
                keyboard.send('backspace')
            if text:
                keyboard.write(text, exact=True)
        except Exception as e:
            print(f"[错误] 模拟输入失败: {e}")
            self.listener.drop_echo()

    def _clear_input_state(self):
        """把正在输入的前缀和候选清干净（不动 last_hwnd，鼠标点外面和上屏后都用它）。"""
        self.listener.current_word = ""
        self.listener.search_prefix = ""
        self.listener.visible = False
        self.listener.current_results = []
        self.listener.current_page = 0
        self.listener.highlight_index = 0
        self.listener.last_commit = None
        self.listener.suppress_candidates = False
        self.listener._reset_case()
        self.pending_word = ""

    def _cursor_in_candidate(self):
        """鼠标现在是不是停在候选框上面。"""
        if not self.candidate_ui.isVisible():
            return False
        try:
            pt = wintypes.POINT()
            ctypes.windll.user32.GetCursorPos(ctypes.byref(pt))
            rect = wintypes.RECT()
            hwnd = int(self.candidate_ui.winId())
            if ctypes.windll.user32.GetWindowRect(hwnd, ctypes.byref(rect)):
                return (rect.left <= pt.x <= rect.right and
                        rect.top <= pt.y <= rect.bottom)
        except Exception:
            pass
        return False

    def check_mouse_click(self):
        """每 50ms 看一眼左键：点在候选框外面就把候选框收起来。

        选词完全交给候选框自己的鼠标事件（见 CandidateWindow.on_mouse_click），
        这里不再判断“点了哪个候选”，所以不会和选词打架。
        """
        state = ctypes.windll.user32.GetAsyncKeyState(0x01)
        if (state & 0x8000) and not (self.last_mouse_state & 0x8000):
            if not self._cursor_in_candidate():
                self.candidate_ui.hide()
                self.delay_timer.stop()
                self._clear_input_state()
        self.last_mouse_state = state

    def handle_mouse_select(self, word, extra_info):
        """鼠标点候选词上屏：确认窗口 → 删前缀并写候选词 → 清输入状态。

        模拟按键会登记到待匹配队列，钩子不会把它们当成用户输入；
        点几次就生效几次，没有冷却和去重。
        """
        prefix = self.listener.current_word
        self.candidate_ui.hide()
        self.delay_timer.stop()

        if not prefix:
            # 没有正在输入的前缀（例如只是点着玩）：只收框
            self._clear_input_state()
            return

        target_hwnd = self.listener.last_hwnd
        if target_hwnd and get_foreground_hwnd() != target_hwnd:
            try:
                ctypes.windll.user32.SetForegroundWindow(target_hwnd)
            except Exception:
                pass
            if get_foreground_hwnd() != target_hwnd:
                self._clear_input_state()
                return

        append_str = ' ' if self.engine.config.get("add_space", True) else ''
        text_to_send = word + append_str
        delete_count = len(prefix)

        if not word.lower().startswith(prefix.lower()):
            self.engine.record_typo(prefix.lower(), word.lower())

        self.listener.last_commit = None
        self._replay(delete_count, text_to_send)

        self.engine.record_selection(word.lower())
        self._clear_input_state()
        self.candidate_ui.highlight_index = 0

    def update_tray_language(self):
        lang = self.engine.config.get("lang", "zh")
        if getattr(self, "_last_tray_lang", None) == lang:
            return
        self._last_tray_lang = lang
        t = LANG_DICT[lang]
        self.act_set.setText(t["menu_set"])
        self.act_quit.setText(t["menu_quit"])
        self.act_pause.setText(t["menu_resume"] if self.paused else t["menu_pause"])

    def _hotkey_variants(self, hotkey):
        """把 "windows+a" 展开成几种写法。

        有的 keyboard 库版本不认 "windows" 这个键名，只认 "left windows" /
        "right windows"，所以先把原始写法排第一，再补上左右 Win 键的写法。
        """
        parts = [p.strip() for p in hotkey.split("+") if p.strip()]
        if not parts:
            return []
        base = "+".join(parts)
        if "windows" not in [p.lower() for p in parts]:
            return [base]
        variants = [base]
        for alias in ("left windows", "right windows"):
            variants.append("+".join(alias if p.lower() == "windows" else p for p in parts))
        return variants

    def register_hotkey(self, hotkey):
        for hid in self._hotkeys:
            try:
                keyboard.remove_hotkey(hid)
            except Exception:
                pass
        self._hotkeys = []

        variants = self._hotkey_variants(hotkey or "")
        if not variants:
            return

        # 先按原样注册；注册不上且是 Win 组合键时，左右 Win 键各注册一次
        try:
            self._hotkeys.append(keyboard.add_hotkey(variants[0], self.toggle_pause))
            return
        except Exception:
            pass

        ok = False
        for combo in variants[1:]:
            try:
                self._hotkeys.append(keyboard.add_hotkey(combo, self.toggle_pause))
                ok = True
            except Exception:
                pass
        if not ok:
            print(f"[警告] 注册快捷键失败: {hotkey}")

    def toggle_pause(self):
        self.paused = not self.paused
        self.listener.paused = self.paused
        
        if self.paused:
            self._set_tray_icon("tray_paused.png")
            self.candidate_ui.hide()
        else:
            self._set_tray_icon("tray_icon.png")
            
        self._last_tray_lang = None
        self.update_tray_language()
        self._update_status_ui()

    def _set_tray_icon(self, filename):
        path = os.path.join(BASE_DIR, "assets", filename)
        if os.path.exists(path):
            self.tray.setIcon(QIcon(path))
        else:
            pixmap = QPixmap(32, 32); pixmap.fill(Qt.transparent)
            painter = QPainter(pixmap); painter.setRenderHint(QPainter.Antialiasing)
            color = "#888888" if "paused" in filename else "#0067C0"
            painter.setBrush(QColor(color)); painter.setPen(Qt.NoPen)
            painter.drawRoundedRect(0, 0, 32, 32, 8, 8)
            painter.setPen(QColor("white")); painter.setFont(QFont("Arial", 16, QFont.Bold))
            text = "P" if "paused" in filename else "A"
            painter.drawText(pixmap.rect(), Qt.AlignCenter, text); painter.end()
            self.tray.setIcon(QIcon(pixmap))

    def _update_status_ui(self):
        if hasattr(self, "settings_ui") and self.settings_ui:
            self.settings_ui.update_status(self.paused)

    def handle_key(self, event_type, key, current_word, extra_info):
        if event_type == "select":
            self.candidate_ui.hide()
            self.pending_word = ""

            curr_hwnd = get_foreground_hwnd()
            if curr_hwnd != self.listener.last_hwnd:
                return

            delete_count = len(current_word)
            append_str = extra_info.replace("__KEY__", "")   # 补不补空格已在监听线程里算好
            text_to_send = key + append_str

            if current_word and not key.lower().startswith(current_word.lower()):
                self.engine.record_typo(current_word.lower(), key.lower())

            self._replay(delete_count, text_to_send)
            self.engine.record_selection(key.lower())

        elif event_type == "undo":
            # 撤销：把刚上屏的词退回成原来的前缀。
            # 前缀补全的词一定以原拼写开头，这时只删掉多出来的尾巴，一个字都不用重打，
            # 屏幕上不会出现“整段消失再打回来”的闪动；模糊/纠错选词才整段重打。
            word, append, prefix = key, current_word, extra_info
            self.candidate_ui.hide()
            self.delay_timer.stop()
            self.pending_word = ""

            if self.listener.last_hwnd and get_foreground_hwnd() != self.listener.last_hwnd:
                self._clear_input_state()
                return

            committed = word + append
            if committed.startswith(prefix):
                delete_count, retype = len(committed) - len(prefix), ""
            else:
                delete_count, retype = len(committed), prefix

            self._replay(delete_count, retype)

            listener = self.listener
            listener.last_commit = None
            listener.current_word = prefix
            listener.search_prefix = ""
            listener.visible = False
            listener.current_results = []
            listener.current_page = 0
            listener.highlight_index = 0
            listener.suppress_candidates = False
            self.pending_word = prefix

            # 20ms 后再查词：给目标程序一点时间把光标画好，候选框一次出现在正确位置
            self.delay_timer.start(20)

        elif event_type == "clear_word":
            self.candidate_ui.hide()
            self.delay_timer.stop()
            self.pending_word = ""
            try: count = int(key)
            except (TypeError, ValueError): count = 0
            if count > 0:
                self._replay(count)

        elif event_type == "page":
            self.candidate_ui.update_candidates(
                self.listener.current_results,
                self.listener.current_page,
                self.engine.config["max_results"]
            )

        elif event_type == "move":
            # 方向键移动高亮：同一页只改高亮（便宜），翻页了才重建候选
            try:
                page_s, hidx_s = extra_info.split(",")
                page, hidx = int(page_s), int(hidx_s)
            except ValueError:
                return
            if page != self.candidate_ui.current_page:
                self.candidate_ui.update_candidates(
                    self.listener.current_results, page, self.engine.config["max_results"])
            self.candidate_ui.set_highlight(hidx)

        elif event_type == "reset":
            self.candidate_ui.hide()
            self.listener.visible = False
            self.delay_timer.stop()
            self.pending_word = ""
            if current_word == "__ENTER__":
                if self.engine.config.get("enter_space", True):
                    try:
                        self.listener.expect_echo(["space"])
                        keyboard.send('space')
                    except Exception as e:
                        self.listener.drop_echo()
                        print(f"[错误] Enter 补空格失败: {e}")

        elif event_type == "update":
            self.pending_word = current_word
            if extra_info == "__IMMEDIATE__":
                self.delay_timer.stop()
                self.trigger_search()
            else:
                self.delay_timer.start(self.engine.config["trigger_delay"])

        self.update_tray_language()

    def trigger_search(self):
        if getattr(self, "ui_block_autocomplete", False):
            self.candidate_ui.hide()
            return

        word = self.pending_word

        if not is_editable_focus():
            self.candidate_ui.hide()
            self.listener.visible = False
            self.listener.search_prefix = ""
            return

        if self.is_excluded():
            self.candidate_ui.hide()
            self.listener.visible = False
            self.listener.search_prefix = ""
            return

        if self.listener.suppress_candidates:
            return

        if len(word) >= self.engine.config["show_length"]:
            # 只把请求丢给后台线程，结果回来后再显示（_on_search_results）
            self._search_seq = self.search_worker.request(word)
        else:
            self.candidate_ui.hide()
            self.listener.visible = False
            self.listener.search_prefix = ""

    def _on_search_results(self, seq, prefix, results):
        """后台查词结果回到主线程：过期结果直接丢掉。"""
        if seq != self._search_seq:
            return
        if prefix != self.pending_word:
            return
        if getattr(self, "ui_block_autocomplete", False):
            return
        if not results:
            self.candidate_ui.hide()
            self.listener.visible = False
            self.listener.search_prefix = ""
            return
        display_results = [self._apply_case(w) for w in results]
        self.listener.current_results = display_results
        self.listener.current_page = 0
        self.listener.highlight_index = 0
        self.listener.visible = True
        self.listener.search_prefix = prefix
        self.candidate_ui.update_candidates(display_results, 0, self.engine.config["max_results"])

    def is_excluded(self):
        if self.engine.config["disable_password"]:
            if is_password_field():
                return True
            _, title = get_active_window_info()
            title_lower = title.lower().strip()
            if len(title_lower) <= 30 and any(w in title_lower for w in ["password", "登录", "密码"]):
                return True
        return False

    def _flush_pending_data(self):
        """每 3 秒统一把「学习频率 / 拼写纠正」数据写一次盘。

        写文件（还带 fsync）比较慢，放在定时器里做，键盘回调里就永远不会因为
        写盘把界面卡住。
        """
        self.engine.flush_learn()
        self.engine.flush_typo()

    def quit_app(self):
        self.learn_timer.stop()
        self.mouse_timer.stop()
        self.delay_timer.stop()
        self.status_timer.stop()
        try:
            self.listener.stop()
            self.listener.wait(1000)
        except Exception: pass
        try:
            self.search_worker.stop()
        except Exception: pass
        try: self.engine.shutdown()
        except Exception: pass
        try: self.candidate_ui.caret_worker.stop()
        except Exception: pass
        try: self.candidate_ui.hide()
        except Exception: pass
        self.app.quit()
#============controller.py==========
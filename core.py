import sys
import os
import json
import re
import time
import keyboard
import ctypes
import threading
import queue
from ctypes import wintypes
from PySide6.QtCore import QThread, Signal

WORD_RE = re.compile(r'^[a-zA-Z]+$')

# ================== 系统底层结构与API ==================
class GUITHREADINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD), ("flags", wintypes.DWORD),
        ("hwndActive", wintypes.HWND), ("hwndFocus", wintypes.HWND),
        ("hwndCapture", wintypes.HWND), ("hwndMenuOwner", wintypes.HWND),
        ("hwndMoveSize", wintypes.HWND), ("hwndCaret", wintypes.HWND),
        ("rcCaret", wintypes.RECT)
    ]

class COMPOSITIONFORM(ctypes.Structure):
    _fields_ = [("dwStyle", wintypes.DWORD),
                ("ptCurrentPos", wintypes.POINT),
                ("rcArea", wintypes.RECT)]

def is_valid_caret_pos(x, y):
    """检查坐标是否在虚拟屏幕范围内（支持负坐标多屏）。用宽松余量兼容物理/逻辑像素差异。"""
    try:
        u = ctypes.windll.user32
        vx = u.GetSystemMetrics(76)
        vy = u.GetSystemMetrics(77)
        vw = u.GetSystemMetrics(78)
        vh = u.GetSystemMetrics(79)
        if vw <= 0 or vh <= 0:
            return x != 0 or y != 0
        margin = 500
        return (vx - margin) <= x < (vx + vw + margin) and (vy - margin) <= y < (vy + vh + margin)
    except Exception:
        return x != 0 or y != 0

def _get_caret_by_uia():
    try:
        import uiautomation as auto
        control = auto.GetFocusedControl()
        if control:
            pattern = control.GetPattern(auto.PatternId.TextPattern2)
            if pattern:
                is_active, text_range = pattern.GetCaretRange()
                if is_active and text_range:
                    rects = text_range.GetBoundingRectangles()
                    if rects:
                        rect = rects[-1]
                        x = int(rect.right)
                        y = int(rect.bottom)
                        if is_valid_caret_pos(x, y):
                            return x, y
            pattern = control.GetPattern(auto.PatternId.TextPattern)
            if pattern:
                selection = pattern.GetSelection()
                if selection and len(selection) > 0:
                    text_range = selection[0]
                    rects = text_range.GetBoundingRectangles()
                    if rects:
                        rect = rects[-1]
                        x = int(rect.right)
                        y = int(rect.bottom)
                        if is_valid_caret_pos(x, y):
                            return x, y
    except ImportError:
        try:
            import comtypes
            import comtypes.client
            from comtypes.gen import UIAutomationClient as UIA
            uia = comtypes.client.CreateObject(UIA.CUIAutomation, interface=UIA.IUIAutomation)
            focused = uia.GetFocusedElement()
            if focused:
                try:
                    pattern = focused.GetCurrentPattern(UIA.UIA_TextPattern2Id)
                    text_pattern = pattern.QueryInterface(UIA.IUIAutomationTextPattern2)
                    is_active, text_range = text_pattern.GetCaretRange()
                    if is_active and text_range:
                        rects = text_range.GetBoundingRectangles()
                        if rects and len(rects) >= 4:
                            l = rects[-4]; t = rects[-3]; w = rects[-2]; h = rects[-1]
                            x = int(l + w)
                            y = int(t + h)
                            if is_valid_caret_pos(x, y):
                                return x, y
                except Exception:
                    pass
        except Exception:
            pass
    except Exception:
        pass
    return None

def _get_caret_by_win32():
    try:
        hwnd = ctypes.windll.user32.GetForegroundWindow()
        if not hwnd: return None
        thread_id = ctypes.windll.user32.GetWindowThreadProcessId(hwnd, None)
        gui_info = GUITHREADINFO(cbSize=ctypes.sizeof(GUITHREADINFO))
        if ctypes.windll.user32.GetGUIThreadInfo(thread_id, ctypes.byref(gui_info)):
            if gui_info.hwndCaret and (gui_info.flags & 0x0001):
                pt = wintypes.POINT(gui_info.rcCaret.left, gui_info.rcCaret.bottom)
                ctypes.windll.user32.ClientToScreen(gui_info.hwndCaret, ctypes.byref(pt))
                if is_valid_caret_pos(pt.x, pt.y):
                    return pt.x, pt.y
    except Exception:
        pass
    return None

def _get_caret_by_ime():
    try:
        hwnd = ctypes.windll.user32.GetForegroundWindow()
        if not hwnd: return None
        thread_id = ctypes.windll.user32.GetWindowThreadProcessId(hwnd, None)
        gui_info = GUITHREADINFO(cbSize=ctypes.sizeof(GUITHREADINFO))
        focus_hwnd = hwnd
        if ctypes.windll.user32.GetGUIThreadInfo(thread_id, ctypes.byref(gui_info)):
            if gui_info.hwndFocus:
                focus_hwnd = gui_info.hwndFocus

        himc = ctypes.windll.imm32.ImmGetContext(focus_hwnd)
        if himc:
            try:
                form = COMPOSITIONFORM()
                form.dwStyle = 0x0002
                if ctypes.windll.imm32.ImmGetCompositionWindow(himc, ctypes.byref(form)):
                    if form.ptCurrentPos.x != 0 or form.ptCurrentPos.y != 0:
                        pt = wintypes.POINT(form.ptCurrentPos.x, form.ptCurrentPos.y)
                        ctypes.windll.user32.ClientToScreen(focus_hwnd, ctypes.byref(pt))
                        if is_valid_caret_pos(pt.x, pt.y):
                            return pt.x, pt.y
            finally:
                ctypes.windll.imm32.ImmReleaseContext(focus_hwnd, himc)
    except Exception:
        pass
    return None

def _get_caret_by_focus_rect():
    try:
        hwnd = ctypes.windll.user32.GetForegroundWindow()
        if not hwnd: return None
        thread_id = ctypes.windll.user32.GetWindowThreadProcessId(hwnd, None)
        gui_info = GUITHREADINFO(cbSize=ctypes.sizeof(GUITHREADINFO))
        focus_hwnd = hwnd
        if ctypes.windll.user32.GetGUIThreadInfo(thread_id, ctypes.byref(gui_info)):
            if gui_info.hwndFocus:
                focus_hwnd = gui_info.hwndFocus
        rect = wintypes.RECT()
        if ctypes.windll.user32.GetWindowRect(focus_hwnd, ctypes.byref(rect)):
            if rect.right > rect.left and rect.bottom > rect.top:
                x = rect.left + 15
                y = rect.bottom - 20
                if is_valid_caret_pos(x, y):
                    return x, y
    except Exception:
        pass
    return None

def get_caret_pos():
    pos = _get_caret_by_uia()
    if pos: return pos
    pos = _get_caret_by_win32()
    if pos: return pos
    pos = _get_caret_by_ime()
    if pos: return pos
    pos = _get_caret_by_focus_rect()
    if pos: return pos
    return None

# ================== 光标异步获取线程 ==================
class CaretWorker(QThread):
    caret_ready = Signal(int, int)

    def __init__(self):
        super().__init__()
        self.req_queue = queue.Queue()
        self.is_running = True

    def run(self):
        try:
            import comtypes
            comtypes.CoInitialize()
        except Exception:
            pass

        while self.is_running:
            try:
                self.req_queue.get(timeout=0.2)
                pos = get_caret_pos()
                if self.is_running:
                    if pos:
                        self.caret_ready.emit(pos[0], pos[1])
                    else:
                        self.caret_ready.emit(-1, -1)
            except queue.Empty:
                pass
            except Exception:
                pass

        try:
            import comtypes
            comtypes.CoUninitialize()
        except Exception:
            pass

    def request(self):
        while not self.req_queue.empty():
            try:
                self.req_queue.get_nowait()
            except queue.Empty:
                break
        self.req_queue.put(1)

    def stop(self):
        self.is_running = False
        self.wait(1000)

# ================== 系统状态判断 ==================
def get_active_window_info():
    hwnd = ctypes.windll.user32.GetForegroundWindow()
    length = ctypes.windll.user32.GetWindowTextLengthW(hwnd)
    buff = ctypes.create_unicode_buffer(length + 1)
    ctypes.windll.user32.GetWindowTextW(hwnd, buff, length + 1)
    return hwnd, buff.value

def get_foreground_hwnd():
    return ctypes.windll.user32.GetForegroundWindow()

def is_password_field():
    try:
        hwnd = ctypes.windll.user32.GetForegroundWindow()
        if not hwnd: return False
        thread_id = ctypes.windll.user32.GetWindowThreadProcessId(hwnd, None)
        gui_info = GUITHREADINFO(cbSize=ctypes.sizeof(GUITHREADINFO))
        if not ctypes.windll.user32.GetGUIThreadInfo(thread_id, ctypes.byref(gui_info)):
            return False
        focus = gui_info.hwndFocus
        if not focus: return False
        GWL_STYLE = -16
        ES_PASSWORD = 0x0020
        style = ctypes.windll.user32.GetWindowLongW(focus, GWL_STYLE)
        return bool(style & ES_PASSWORD)
    except Exception:
        return False

def is_input_context():
    try:
        hwnd = ctypes.windll.user32.GetForegroundWindow()
        if not hwnd:
            return False
        class_name = ctypes.create_unicode_buffer(256)
        ctypes.windll.user32.GetClassNameW(hwnd, class_name, 256)
        top_class = class_name.value
        shell_classes = {
            "Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd", 
            "NotifyIconOverflowWindow", "MultitaskingViewFrame", "ForegroundStaging",
            "SysListView32", "DirectUIHWND", "StartMenuExperienceHost", "SearchApp",
            "Windows.UI.Core.CoreWindow"
        }
        if top_class in shell_classes:
            return False
        thread_id = ctypes.windll.user32.GetWindowThreadProcessId(hwnd, None)
        gui_info = GUITHREADINFO(cbSize=ctypes.sizeof(GUITHREADINFO))
        if ctypes.windll.user32.GetGUIThreadInfo(thread_id, ctypes.byref(gui_info)):
            focus_hwnd = gui_info.hwndFocus
            if focus_hwnd:
                f_class_name = ctypes.create_unicode_buffer(256)
                ctypes.windll.user32.GetClassNameW(focus_hwnd, f_class_name, 256)
                focus_class = f_class_name.value
                if focus_class in shell_classes:
                    return False
        return True
    except Exception:
        return True

def is_ime_active():
    """
    检测中文输入法是否处于 Native（中文）激活状态。

    - 硬过滤：非中文键盘布局直接返回 False（避免 TSF 应用误报）
    - 中文布局下：IMM32 → ImmGetDefaultIMEWnd → 兜底 False
      兜底 False 而非旧的 True，避免 Chrome/VS Code 等 TSF 应用下
      所有字母键被吞导致候选框永远不弹出。
    """
    try:
        hwnd = ctypes.windll.user32.GetForegroundWindow()
        if not hwnd: return False
        thread_id = ctypes.windll.user32.GetWindowThreadProcessId(hwnd, None)
        if not thread_id:
            return False

        kl = ctypes.windll.user32.GetKeyboardLayout(thread_id) & 0xFFFF
        chinese_layouts = {0x0804, 0x0404, 0x0C04, 0x1004}
        if kl not in chinese_layouts:
            return False

        gui_info = GUITHREADINFO(cbSize=ctypes.sizeof(GUITHREADINFO))
        focus_hwnd = hwnd
        if ctypes.windll.user32.GetGUIThreadInfo(thread_id, ctypes.byref(gui_info)):
            if gui_info.hwndFocus:
                focus_hwnd = gui_info.hwndFocus

        IME_CMODE_NATIVE = 0x0001

        himc = ctypes.windll.imm32.ImmGetContext(focus_hwnd)
        if himc:
            try:
                if not ctypes.windll.imm32.ImmGetOpenStatus(himc):
                    return False
                mode = ctypes.c_uint32()
                conv = ctypes.c_uint32()
                if ctypes.windll.imm32.ImmGetConversionStatus(himc, ctypes.byref(mode), ctypes.byref(conv)) != 0:
                    return bool(mode.value & IME_CMODE_NATIVE)
                return False
            finally:
                ctypes.windll.imm32.ImmReleaseContext(focus_hwnd, himc)

        ime_wnd = ctypes.windll.imm32.ImmGetDefaultIMEWnd(focus_hwnd)
        if ime_wnd:
            WM_IME_CONTROL = 0x0283
            IMC_GETOPENSTATUS = 0x0005
            IMC_GETCONVERSIONMODE = 0x0001
            res = ctypes.c_size_t()
            ok = ctypes.windll.user32.SendMessageTimeoutW(
                ime_wnd, WM_IME_CONTROL, IMC_GETOPENSTATUS, 0, 0x0002, 100, ctypes.byref(res)
            )
            if ok and res.value != 0:
                res2 = ctypes.c_size_t()
                ok2 = ctypes.windll.user32.SendMessageTimeoutW(
                    ime_wnd, WM_IME_CONTROL, IMC_GETCONVERSIONMODE, 0, 0x0002, 100, ctypes.byref(res2)
                )
                if ok2:
                    return bool(res2.value & IME_CMODE_NATIVE)
                return False

        return False
    except Exception:
        return False

def bounded_levenshtein(s1, s2, max_dist):
    if s1 == s2: return 0
    if abs(len(s1) - len(s2)) > max_dist: return max_dist + 1
    if len(s1) > len(s2): s1, s2 = s2, s1
    prev = list(range(len(s1) + 1))
    for i, c2 in enumerate(s2, 1):
        curr = [i]
        row_min = i
        for j, c1 in enumerate(s1, 1):
            cost = 0 if c1 == c2 else 1
            val = min(prev[j] + 1, curr[j - 1] + 1, prev[j - 1] + cost)
            curr.append(val)
            if val < row_min: row_min = val
        if row_min > max_dist: return max_dist + 1
        prev = curr
    return prev[-1]

# ================== 多语言字典 ==================
LANG_DICT = {
    "zh": {
        "title": "EnglishAutoComplete - 设置", "tab_gen": "常规与行为", "tab_ui": "外观与皮肤",
        "tab_dict": "词库与配置", "tab_priv": "隐私与排除", "lang": "界面语言:",
        "autostart": "开机自动启动", "delay": "触发延迟(ms):", "min_len": "最小触发长度:",
        "max_res": "最大候选数:", "add_space": "补全后自动加空格", "fuzzy": "开启模糊匹配 (拼写纠错)",
        "block_short": "过滤掉长度 ≤2 的词 (减少无意义候选)",
        "undo_cap": "智能撤销 (上屏后按退格，可撤销并恢复之前的拼写)",
        "skip_ime": "中文输入法激活时暂停补全 (避免与输入法候选框冲突)",
        "ui_style": "候选框皮肤:", "font_size": "字体大小:", "preview": "预览效果:",
        "dict_path": "当前主词库:", "change_dict": "更改", "import_prof": "导入配置与词频",
        "export_prof": "导出配置与词频", "enable_learn": "记录使用频率 (越常用越靠前)",
        "learn_tip": "注：学习数据保存在独立文件中，不会修改原 txt",
        "disable_pwd": "密码框/敏感输入框禁用补全",
        "save_btn": "保存并应用", "reset_btn": "还原默认设置",
        "menu_set": "设置", "menu_quit": "退出"
    },
    "en": {
        "title": "EnglishAutoComplete - Settings", "tab_gen": "General", "tab_ui": "Appearance",
        "tab_dict": "Dictionary & Profile", "tab_priv": "Privacy", "lang": "Language:",
        "autostart": "Start with Windows", "delay": "Trigger Delay(ms):", "min_len": "Min Word Length:",
        "max_res": "Max Candidates:", "add_space": "Add Space after completion", "fuzzy": "Enable Fuzzy Match (Typo correction)",
        "block_short": "Filter out words with length ≤ 2",
        "undo_cap": "Smart Undo (Press Backspace after completion to restore)",
        "skip_ime": "Pause when IME is active (avoid IME popup conflict)",
        "ui_style": "UI Style:", "font_size": "Font Size:", "preview": "Preview:",
        "dict_path": "Current Dict:", "change_dict": "Change", "import_prof": "Import Profile",
        "export_prof": "Export Profile", "enable_learn": "Learn Frequency",
        "learn_tip": "Note: Saved in a separate file, original txt untouched",
        "disable_pwd": "Disable in password fields",
        "save_btn": "Save & Apply", "reset_btn": "Restore Defaults",
        "menu_set": "Settings", "menu_quit": "Quit"
    }
}

# ================== 配置管理 ==================
def get_base_dir():
    if getattr(sys, 'frozen', False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))

BASE_DIR = get_base_dir()
DATA_DIR = os.path.join(BASE_DIR, "data")
CONFIG_FILE = os.path.join(DATA_DIR, "config.json")
LEARN_FILE = os.path.join(DATA_DIR, "learn.json")

def resolve_path(p):
    if not p: return p
    return p if os.path.isabs(p) else os.path.normpath(os.path.join(BASE_DIR, p))

def make_portable_path(p):
    if not p: return p
    abs_p = p if os.path.isabs(p) else os.path.join(BASE_DIR, p)
    abs_p = os.path.abspath(abs_p)
    try:
        rel = os.path.relpath(abs_p, BASE_DIR)
        if rel != ".." and not rel.startswith(".." + os.sep):
            return rel
    except ValueError:
        pass
    return abs_p

DEFAULT_CONFIG = {
    "dict_path": "data/20k.txt",
    "max_results": 5, "block_short_words": True, "show_length": 2,
    "font_size": 12, "ui_style": "win11", "lang": "zh",
    "trigger_delay": 50, "add_space": True, "enable_learn": True,
    "fuzzy_match": True, "undo_cap": True, "autostart": False,
    "disable_password": True, "skip_ime": True,
}

def load_json(file, default):
    if os.path.exists(file):
        try:
            with open(file, 'r', encoding='utf-8') as f:
                return json.load(f)
        except Exception as e:
            print(f"[警告] 读取 {file} 失败: {e}，使用默认值")
    return default

def save_json(file, data):
    directory = os.path.dirname(file)
    if directory:
        os.makedirs(directory, exist_ok=True)
    tmp = f"{file}.{os.getpid()}.{threading.get_ident()}.tmp"
    try:
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False, indent=4)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, file)
    finally:
        if os.path.exists(tmp):
            try: os.remove(tmp)
            except OSError: pass

VALID_UI_STYLES = ("win11", "win10_old", "win10_new", "dark", "minimal", "green")

def _as_bool(value, default):
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "on")
    return default

def _as_int(value, default, lo, hi):
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, number))

def normalize_config(raw):
    cfg = DEFAULT_CONFIG.copy()
    if not isinstance(raw, dict):
        return cfg
    if isinstance(raw.get("dict_path"), str) and raw["dict_path"].strip():
        cfg["dict_path"] = raw["dict_path"]
    if raw.get("lang") in ("zh", "en"):
        cfg["lang"] = raw["lang"]
    if raw.get("ui_style") in VALID_UI_STYLES:
        cfg["ui_style"] = raw["ui_style"]
    cfg["max_results"] = _as_int(raw.get("max_results", cfg["max_results"]), cfg["max_results"], 1, 9)
    cfg["show_length"] = _as_int(raw.get("show_length", cfg["show_length"]), cfg["show_length"], 1, 5)
    cfg["font_size"] = _as_int(raw.get("font_size", cfg["font_size"]), cfg["font_size"], 8, 24)
    cfg["trigger_delay"] = _as_int(raw.get("trigger_delay", cfg["trigger_delay"]), cfg["trigger_delay"], 0, 500)
    for key in ("block_short_words", "add_space", "enable_learn", "fuzzy_match",
                "undo_cap", "autostart", "disable_password", "skip_ime"):
        cfg[key] = _as_bool(raw.get(key, cfg[key]), cfg[key])
    return cfg

def find_local_dict(original_path=None):
    candidates = []
    if original_path:
        basename = os.path.basename(original_path)
        candidates.extend([
            os.path.join(BASE_DIR, "data", basename),
            os.path.join(BASE_DIR, basename),
        ])
    candidates.extend([
        os.path.join(BASE_DIR, "data", "20k.txt"),
        os.path.join(BASE_DIR, "20k.txt"),
        os.path.join(DATA_DIR, "20k.txt"),
    ])
    for c in candidates:
        if os.path.exists(c):
            return c
    return None

def set_autostart(enable):
    """
    设置 / 取消开机自启动。
    修复要点：pythonw.exe 从 sys.executable 所在目录动态推导，换环境/便携版移动后自动对齐。
    """
    try:
        import winreg
        key_path = r"Software\Microsoft\Windows\CurrentVersion\Run"
        app_name = "EnglishAutoComplete"

        if enable:
            if getattr(sys, 'frozen', False):
                cmd = f'"{os.path.abspath(sys.executable)}"'
            else:
                py_dir = os.path.dirname(os.path.abspath(sys.executable))
                pyw = os.path.join(py_dir, "pythonw.exe")
                if not os.path.exists(pyw):
                    pyw = os.path.abspath(sys.executable)
                main_py = os.path.join(BASE_DIR, "main.py")
                cmd = f'"{pyw}" "{main_py}"'

            existing = None
            try:
                k = winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_READ)
                try:
                    existing, _ = winreg.QueryValueEx(k, app_name)
                except FileNotFoundError:
                    existing = None
                finally:
                    winreg.CloseKey(k)
            except FileNotFoundError:
                existing = None

            if existing == cmd:
                return True

            key = winreg.CreateKey(winreg.HKEY_CURRENT_USER, key_path)
            try:
                winreg.SetValueEx(key, app_name, 0, winreg.REG_SZ, cmd)
            finally:
                winreg.CloseKey(key)
            print(f"[提示] 已开启开机自启动: {cmd}")
        else:
            try:
                key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_SET_VALUE)
                try:
                    winreg.DeleteValue(key, app_name)
                except FileNotFoundError:
                    pass
                finally:
                    winreg.CloseKey(key)
            except FileNotFoundError:
                pass
            print("[提示] 已关闭开机自启动")
        return True
    except Exception as e:
        print(f"[警告] 设置开机自启动失败: {e}")
        return False

# ================== 词库核心引擎 ==================
class WordEngine:
    RECENT_WINDOW = 7 * 24 * 3600
    RECENT_BONUS = 3000

    def __init__(self):
        if not os.path.exists(DATA_DIR): os.makedirs(DATA_DIR)
        self.config = normalize_config(load_json(CONFIG_FILE, {}))
        if self.config.get("dict_path"):
            self.config["dict_path"] = make_portable_path(self.config["dict_path"])
        self.learn_data = self._normalize_learn(load_json(LEARN_FILE, {}))
        self.words = []
        self._learn_dirty = False
        self.dict_error = None
        self._dict_lock = threading.Lock()
        self._learn_lock = threading.Lock()
        self._dict_gen = 0
        self.dict_loaded = threading.Event()
        self.reload_dictionary()

        if self.config.get("autostart"):
            try:
                set_autostart(True)
            except Exception:
                pass

    def _normalize_learn(self, raw):
        normalized = {}
        if not isinstance(raw, dict):
            return normalized
        for k, v in raw.items():
            if isinstance(v, dict):
                try:
                    count = int(v.get("count", 0))
                except (TypeError, ValueError):
                    count = 0
                try:
                    last = float(v.get("last", 0))
                except (TypeError, ValueError):
                    last = 0.0
                normalized[k] = {"count": count, "last": last}
            else:
                try:
                    count = int(v)
                except (TypeError, ValueError):
                    count = 0
                normalized[k] = {"count": count, "last": 0.0}
        return normalized

    def _learn_score(self, word, learn_data=None):
        data = self.learn_data if learn_data is None else learn_data
        entry = data.get(word)
        if not entry: return 0
        if isinstance(entry, dict):
            count = entry.get("count", 0)
            last = entry.get("last", 0)
            score = count * 1000
            if last and (time.time() - last) <= self.RECENT_WINDOW:
                score += self.RECENT_BONUS
            return score
        return int(entry) * 1000

    def reload_dictionary(self):
        with self._dict_lock:
            self._dict_gen += 1
            gen = self._dict_gen
        self.dict_loaded.clear()
        threading.Thread(target=self._load_dict_task, args=(gen,), daemon=True).start()

    def _load_dict_task(self, gen=None):
        dict_error = None
        path = resolve_path(self.config["dict_path"])
        if not os.path.exists(path):
            local = find_local_dict(path)
            if local:
                self.config["dict_path"] = make_portable_path(local)
                try:
                    save_json(CONFIG_FILE, self.config)
                except Exception:
                    pass
                path = local
                print(f"[提示] 已自动回退词库: {local}")

        temp_words = []
        if not os.path.exists(path):
            dict_error = f"词库文件不存在: {path}（dict_path={self.config['dict_path']}）"
            print(f"[警告] {dict_error}")
        else:
            try:
                block_short = self.config["block_short_words"]
                with open(path, 'r', encoding='utf-8') as f:
                    for index, line in enumerate(f):
                        parts = line.strip().split()
                        if not parts: continue
                        word = parts[0].lower()
                        if not WORD_RE.match(word): continue
                        if block_short and len(word) <= 2: continue
                        if len(parts) > 1 and parts[1].isdigit():
                            freq = int(parts[1])
                        else:
                            freq = max(100000 - index, 1)
                        temp_words.append((word, freq))
            except Exception as e:
                dict_error = f"读取主词库失败: {e}"
                print(dict_error)

        with self._dict_lock:
            if gen is not None and gen != self._dict_gen:
                return
            self.words = temp_words
            self.dict_error = dict_error
            self.dict_loaded.set()

    def save_learn(self):
        with self._learn_lock:
            snapshot = dict(self.learn_data)
        save_json(LEARN_FILE, snapshot)

    def record_selection(self, word):
        if not word or not self.config["enable_learn"]:
            return
        now = time.time()
        with self._learn_lock:
            entry = self.learn_data.get(word)
            if isinstance(entry, dict):
                entry["count"] = entry.get("count", 0) + 1
                entry["last"] = now
            else:
                self.learn_data[word] = {"count": 1, "last": now}
            self._learn_dirty = True

    def flush_learn(self):
        if getattr(self, "_learn_dirty", False):
            try:
                self.save_learn()
                self._learn_dirty = False
            except Exception as e:
                print(f"[警告] 保存学习数据失败: {e}")

    def search(self, prefix):
        if not prefix: return []
        if not self.dict_loaded.is_set():
            self.dict_loaded.wait(timeout=0.5)
        if not self.words:
            return []
        matched = []
        prefix_lower = prefix.lower()
        enable_learn = self.config["enable_learn"]
        max_results = self.config["max_results"]

        with self._dict_lock:
            local_words = self.words[:]
        with self._learn_lock:
            learn_snapshot = dict(self.learn_data) if enable_learn else {}

        for word, freq in local_words:
            if word.startswith(prefix_lower):
                score = freq + 1000000
                if enable_learn:
                    score += self._learn_score(word, learn_snapshot)
                matched.append((score, len(word), word))

        fuzzy_trigger_threshold = max_results * 2
        if self.config.get("fuzzy_match") and len(prefix_lower) >= 3 and len(matched) < fuzzy_trigger_threshold:
            max_dist = 2 if len(prefix_lower) <= 5 else 3
            first_char = prefix_lower[0]
            plen = len(prefix_lower)
            for word, freq in local_words:
                if word[0] != first_char: continue
                if word.startswith(prefix_lower): continue
                w_prefix = word[:plen] if len(word) >= plen else word
                dist = bounded_levenshtein(prefix_lower, w_prefix, max_dist)
                if dist <= max_dist:
                    ratio = 1.0 - dist / max(plen, 1)
                    score = freq * ratio
                    if enable_learn:
                        score += self._learn_score(word, learn_snapshot)
                    matched.append((score, len(word), word))

        seen = set()
        unique_matched = []
        matched.sort(key=lambda x: (-x[0], x[1]))
        for item in matched:
            if item[2] not in seen:
                seen.add(item[2])
                unique_matched.append(item)
                if len(unique_matched) >= 50:
                    break

        return [w for _, _, w in unique_matched]

# ================== 全局键盘监听 ==================
IGNORE_KEYS = {
    'shift', 'left shift', 'right shift',
    'ctrl', 'left ctrl', 'right ctrl',
    'alt', 'left alt', 'right alt', 'alt gr',
    'caps lock', 'num lock', 'scroll lock',
    'windows', 'left windows', 'right windows',
    'menu',
}

class KeyboardListener(QThread):
    key_pressed = Signal(str, str, str, str)

    def __init__(self, engine):
        super().__init__()
        self.engine = engine
        self.current_word = ""
        self.is_running = True
        self.hook_id = None
        self.current_results = []
        self.visible = False
        self.current_page = 0
        self.highlight_index = 0
        self.last_hwnd = 0
        self.last_autocorrect = None
        self.search_prefix = ""
        # 回灌抑制：主线程通过 keyboard.send / write 模拟输入时，
        # 这些由自己注入的按键事件不应该被本 hook 处理。
        self.pending_echoes = 0
        self.echo_deadline = 0.0
        self.is_sending = False
        # 关闭补全标志：Enter 关闭候选框后置 True，用户继续打字时不弹候选。
        # 空格 / 非字母 / 切换窗口 / Esc 等中断输入的操作会清除此标志。
        self.suppress_candidates = False

    def run(self):
        try:
            self.hook_id = keyboard.hook(self.on_key_event, suppress=True)
        except Exception as e:
            print(f"[警告] suppress=True 挂载失败，回退为不拦截模式: {e}")
            self.hook_id = keyboard.hook(self.on_key_event, suppress=False)

    def stop(self):
        self.is_running = False
        if self.hook_id: keyboard.unhook(self.hook_id)

    def on_key_event(self, event):
        if not self.is_running: return True
        if event.event_type != keyboard.KEY_DOWN: return True

        # 回灌抑制：在预期窗口内消耗掉本次模拟输入的按键，不处理
        if time.time() < self.echo_deadline:
            if self.pending_echoes > 0:
                self.pending_echoes -= 1
            return True
        else:
            if self.pending_echoes > 0:
                self.pending_echoes = 0
            if self.is_sending:
                self.is_sending = False

        key = event.name

        if key in IGNORE_KEYS:
            return True

        if keyboard.is_pressed('ctrl') or keyboard.is_pressed('alt') or keyboard.is_pressed('windows'):
            return True

        curr_hwnd = get_foreground_hwnd()
        if curr_hwnd != self.last_hwnd:
            self.current_word = ""
            self.visible = False
            self.search_prefix = ""
            self.last_hwnd = curr_hwnd
            self.last_autocorrect = None
            self.suppress_candidates = False
            self.key_pressed.emit("reset", "", "", "")

        config = self.engine.config

        if config.get("undo_cap", True) and key == 'backspace' and self.last_autocorrect:
            if time.time() - self.last_autocorrect["timestamp"] < 3.0:
                info = self.last_autocorrect
                self.last_autocorrect = None
                self.current_word = info["prefix"]
                self.key_pressed.emit("undo_autocorrect", info["word"], info["append"], info["prefix"])
                self.key_pressed.emit("update", "", self.current_word, "")
                return False
            else:
                self.last_autocorrect = None

        if key != 'backspace':
            self.last_autocorrect = None

        # 分页（仅 visible 时）
        if self.visible and key in ['-', '=', '[', ']']:
            max_res = config["max_results"]
            total_pages = (len(self.current_results) + max_res - 1) // max_res
            if key in ['=', ']']:
                if self.current_page < total_pages - 1:
                    self.current_page += 1
                    self.key_pressed.emit("page", "", "", "")
            else:
                if self.current_page > 0:
                    self.current_page -= 1
                    self.key_pressed.emit("page", "", "", "")
            return False

        # ============ Esc：清空用户当前打出的所有字符，彻底放弃本次输入 ============
        # 无论候选框是否显示，只要 current_word 非空就拦截 Esc，
        # 通过 clear_word 事件让 controller 用 backspace 删除屏幕上对应的字符。
        if key == 'esc' and self.current_word:
            delete_count = len(self.current_word)
            self.current_word = ""
            self.visible = False
            self.current_results = []
            self.search_prefix = ""
            self.suppress_candidates = False
            self.key_pressed.emit("clear_word", str(delete_count), "", "")
            return False

        # ============ visible 状态下的按键（数字 / Tab / Enter / 空格） ============
        if self.visible:
            if key.isdigit() and key != '0':
                if self.search_prefix != self.current_word:
                    self.current_word = ""
                    self.visible = False
                    self.current_results = []
                    self.search_prefix = ""
                    self.suppress_candidates = False
                    self.key_pressed.emit("reset", "", "", "")
                    return True
                key_num = int(key)
                if key_num <= config["max_results"]:
                    idx = key_num - 1 + (self.current_page * config["max_results"])
                    if idx < len(self.current_results):
                        self.trigger_select(idx, append_char="")
                        return False
                self.current_word = ""
                self.visible = False
                self.current_results = []
                self.search_prefix = ""
                self.suppress_candidates = False
                self.key_pressed.emit("reset", "", "", "")
                return True
            elif key == 'tab':
                base = self.current_page * config["max_results"]
                self.trigger_select(base + self.highlight_index, append_char='')
                return False
            elif key == 'enter':
                # ============ Enter：关闭候选框，保留用户已打的字 ============
                # 不触发补全；之后的字母继续累积到 current_word 但不弹候选，
                # 直到用户按空格 / 标点 / 切换窗口 / Esc 结束本次输入。
                self.visible = False
                self.current_results = []
                self.search_prefix = ""
                self.suppress_candidates = True
                self.key_pressed.emit("reset", key, "", "")
                return False
            elif key == 'space':
                base = self.current_page * config["max_results"]
                self.trigger_select(base + self.highlight_index, append_char=' ')
                return False
            elif key != 'backspace' and not (len(key) == 1 and key.isalpha()):
                self.current_word = ""
                self.current_results = []
                self.visible = False
                self.search_prefix = ""
                self.suppress_candidates = False
                self.key_pressed.emit("reset", key, "", "")
                return True

        # ============ backspace ============
        if key == 'backspace':
            if not is_input_context():
                self.current_word = ""
                self.visible = False
                self.search_prefix = ""
                self.suppress_candidates = False
                self.key_pressed.emit("reset", key, "", "")
                return True
            self.current_word = self.current_word[:-1]
            self.suppress_candidates = False
            self.key_pressed.emit("update", key, self.current_word, "")
            return True

        # ============ 非单字符键（含 visible=False 时的 space / tab / enter 等） ============
        if len(key) > 1:
            self.current_word = ""
            self.visible = False
            self.current_results = []
            self.search_prefix = ""
            self.suppress_candidates = False
            self.key_pressed.emit("reset", key, "", "")
            return True

        # ============ 字母输入 ============
        if key.isalpha():
            if not is_input_context():
                self.current_word = ""
                self.visible = False
                self.search_prefix = ""
                self.suppress_candidates = False
                self.key_pressed.emit("reset", key, "", "")
                return True

            if config.get("skip_ime", True) and is_ime_active():
                if self.current_word:
                    self.current_word = ""
                    self.visible = False
                    self.search_prefix = ""
                    self.suppress_candidates = False
                    self.key_pressed.emit("reset", "", "", "")
                return True

            self.current_word += key
            # Enter 关闭补全后，用户继续打字只累积、不弹候选
            if self.suppress_candidates:
                return True
            if self.visible:
                self.key_pressed.emit("update", key, self.current_word, "__IMMEDIATE__")
            else:
                self.key_pressed.emit("update", key, self.current_word, "")
            return True

        # ============ 其他单字符（标点等）：结束本次输入 ============
        if self.current_word or self.visible:
            self.current_word = ""
            self.current_results = []
            self.visible = False
            self.search_prefix = ""
            self.suppress_candidates = False
            self.key_pressed.emit("reset", key, "", "")
        else:
            self.suppress_candidates = False
        return True

    def trigger_select(self, index, append_char=""):
        if index >= len(self.current_results): return
        selected_word = self.current_results[index]

        extra_info = f"__KEY__{append_char}"

        cfg = self.engine.config
        final_append = append_char
        if not final_append:
            final_append = ' ' if cfg["add_space"] else ''

        self.last_autocorrect = {
            "word": selected_word,
            "append": final_append,
            "prefix": self.current_word,
            "timestamp": time.time()
        }

        self.key_pressed.emit("select", selected_word, self.current_word, extra_info)
        self.current_word = ""
        self.visible = False
        self.current_results = []
        self.search_prefix = ""
        self.suppress_candidates = False
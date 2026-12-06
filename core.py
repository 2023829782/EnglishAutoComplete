#============core.py==========
import sys
import os
import copy
import json
import re
import time
import math
import keyboard
import ctypes
from ctypes import wintypes
import threading
import queue
from collections import deque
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
    try:
        u = ctypes.windll.user32
        vx = u.GetSystemMetrics(76); vy = u.GetSystemMetrics(77)
        vw = u.GetSystemMetrics(78); vh = u.GetSystemMetrics(79)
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
                        x = int(rect.right); y = int(rect.bottom)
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
                        x = int(rect.right); y = int(rect.bottom)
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
                            x = int(l + w); y = int(t + h)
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

def get_caret_pos_fast():
    """只走 Win32 / IME 两条快路径（毫秒级）。

    候选框要出现在光标旁边，这一步必须在“显示窗口之前”做完，
    所以才单独拆出来：UIA 那条路径可能要几十毫秒，不适合放在显示前。
    """
    for fn in (_get_caret_by_win32, _get_caret_by_ime):
        pos = fn()
        if pos:
            return pos
    return None


def get_caret_pos():
    """完整查找：先快路径，实在拿不到再用 UI Automation 兜底。"""
    pos = get_caret_pos_fast()
    if pos:
        return pos
    return _get_caret_by_uia()

# ================== 光标异步获取线程 ==================
class CaretWorker(QThread):
    caret_ready = Signal(int, int)

    def __init__(self):
        super().__init__()
        self.req_queue = queue.Queue()
        self.is_running = True
        self._fail_count = 0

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
                        self._fail_count = 0
                        self.caret_ready.emit(pos[0], pos[1])
                    else:
                        self._fail_count += 1
                        if self._fail_count >= 2:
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
        if not ctypes.windll.user32.GetGUIThreadInfo(thread_id, ctypes.byref(gui_info)):
            return True
        focus_hwnd = gui_info.hwndFocus
        if not focus_hwnd:
            return False

        f_class_name = ctypes.create_unicode_buffer(256)
        ctypes.windll.user32.GetClassNameW(focus_hwnd, f_class_name, 256)
        focus_class = f_class_name.value
        if focus_class in shell_classes:
            return False

        if not ctypes.windll.user32.IsWindowVisible(focus_hwnd):
            return False

        return True
    except Exception:
        return True

# 这些窗口类名基本都代表“能打字的地方”（浏览器、Electron、Office、终端、UWP 等）
EDITABLE_CLASS_HINTS = (
    "EDIT", "RICHEDIT", "SCINTILLA", "TEXT", "MOZILLA", "CHROME_RENDER",
    "CHROME_WIDGETWIN", "SUNAWT", "CONSOLEWINDOWCLASS", "WINDOWS.UCORE",
    "WINDOWSUICORE", "WEBVIEW", "CEF", "HWNDWRAPPER", "TEDIT", "TMEMO",
    "TRICHEDIT", "AFX", "QWINDOW", "CASCADIA",
)


def is_editable_focus():
    """判断当前焦点是不是“真的能打字的地方”。

    以前只排除了桌面/任务栏，所以像资源管理器、播放器之类的窗口里随便按个键
    也会弹候选框。这里改成两条硬条件：
      1) 焦点控件本身长得像编辑框（类名命中白名单），或者
      2) 系统报告了可见的光标（hwndCaret），有光标才说明字会落在光标处。
    两条都不满足就不弹框。
    """
    try:
        user32 = ctypes.windll.user32
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return False

        # 别在自己的设置窗口里弹候选（那本来就不需要补全）
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value == ctypes.windll.kernel32.GetCurrentProcessId():
            return False

        class_name = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(hwnd, class_name, 256)
        top_class = class_name.value.upper()
        shell_classes = {
            "PROGMAN", "WORKERW", "SHELL_TRAYWND", "SHELL_SECONDARYTRAYWND",
            "NOTIFYICONOVERFLOWWINDOW", "MULTITASKINGVIEWFRAME", "FOREGROUNDSTAGING",
            "SYSLISTVIEW32", "DIRECTUIHWND", "STARTMENUEXPERIENCEHOST", "SEARCHAPP",
            "WINDOWS.UI.CORE.COREWINDOW", "APPLICATIONFRAMEWINDOW",
        }
        if top_class in shell_classes:
            return False

        tid = user32.GetWindowThreadProcessId(hwnd, None)
        info = GUITHREADINFO(cbSize=ctypes.sizeof(GUITHREADINFO))
        if not user32.GetGUIThreadInfo(tid, ctypes.byref(info)):
            return True

        focus = info.hwndFocus
        if not focus:
            return False
        if info.hwndCaret and user32.IsWindowVisible(info.hwndCaret):
            return True

        f_name = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(focus, f_name, 256)
        focus_class = f_name.value.upper()
        if focus_class in shell_classes:
            return False
        if not user32.IsWindowVisible(focus):
            return False
        return any(h in focus_class for h in EDITABLE_CLASS_HINTS)
    except Exception:
        return True


def is_ime_active():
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
                mode = ctypes.c_uint32(); conv = ctypes.c_uint32()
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
        curr = [i]; row_min = i
        for j, c1 in enumerate(s1, 1):
            cost = 0 if c1 == c2 else 1
            val = min(prev[j] + 1, curr[j - 1] + 1, prev[j - 1] + cost)
            curr.append(val)
            if val < row_min: row_min = val
        if row_min > max_dist: return max_dist + 1
        prev = curr
    return prev[-1]

def bounded_damerau_levenshtein(s1, s2, max_dist):
    """Damerau-Levenshtein（OSA 版本）：相邻交换计 1 步。

    算法和以前完全一样，只是把“每一行都新建一个列表”改成 3 条固定列表轮换使用，
    临时对象少了很多，模糊匹配（拼写纠错）大约快了一倍。
    """
    if s1 == s2: return 0
    la, lb = len(s1), len(s2)
    if abs(la - lb) > max_dist: return max_dist + 1
    if la > lb:
        s1, s2 = s2, s1
        la, lb = lb, la
    if la == 0: return lb

    prev2 = [0] * (la + 1)        # 行 i-2，只用于相邻交换
    prev = list(range(la + 1))    # 行 i-1
    cur = [0] * (la + 1)          # 行 i（旧 prev2 会被拿来复用，不再新建）
    for i in range(1, lb + 1):
        c2 = s2[i - 1]
        cur[0] = i
        row_min = i
        for j in range(1, la + 1):
            c1 = s1[j - 1]
            val = prev[j] + 1                           # 删除
            t = cur[j - 1] + 1                          # 插入
            if t < val: val = t
            t = prev[j - 1] + (0 if c1 == c2 else 1)    # 替换
            if t < val: val = t
            if i > 1 and j > 1 and c1 == s2[i - 2] and s1[j - 2] == c2:
                t = prev2[j - 2] + 1                    # 相邻两字符交换
                if t < val: val = t
            cur[j] = val
            if val < row_min: row_min = val
        if row_min > max_dist: return max_dist + 1      # 这一行已经不可能达标，提前结束
        prev2, prev, cur = prev, cur, prev2
    return prev[la]

# ================== 多语言字典 ==================
LANG_DICT = {
    "zh": {
        "title": "EnglishAutoComplete - 设置",
        "tab_gen": "常规与行为",
        "tab_ui": "外观与皮肤",
        "tab_dict": "词库与配置",
        "tab_typo": "拼写纠正",
        "tab_priv": "隐私与排除",
        "lang": "界面语言:",
        "autostart": "开机自动启动",
        "delay": "触发延迟(ms):",
        "min_len": "最小触发长度:",
        "max_res": "最大候选数:",
        "add_space": "补全后自动加空格",
        "enter_space": "Enter 上屏后自动加空格",
        "force_case": "专有名词按词表大写（如 English）",
        "fuzzy": "开启模糊匹配 (拼写纠错)",
        "block_short": "过滤掉长度 ≤2 的词",
        "undo_cap": "智能撤销 (上屏后按退格，可撤销并恢复之前的拼写)",
        "skip_ime": "中文输入法激活时暂停补全",
        "smart_case": "智能大写 (候选词大小写跟随 Shift/CapsLock)",
        "page_bracket": "使用 [ ] 按键翻页",
        "page_minus": "使用 - = 按键翻页",
        "pause_hotkey": "暂停/恢复快捷键:",
        "ui_style": "候选框皮肤:",
        "font_size": "字体大小:",
        "box_size": "边框大小:",
        "doc_btn": "说明文档",
        "doc_title": "说明文档",
        "doc_text": "EnglishAutoComplete 是 Windows 10/11 上的本地英文单词自动补全工具。\n目前智能撤销功能还有 bug。\n\n基础操作：\n1. 输入英文，满足长度就弹出候选框。\n2. 选单词：\n　· 数字 1-9：直接选对应单词\n　· Tab：选高亮的词\n　· 空格：选词并自动加空格\n　· ↑ ↓：切换高亮\n　· [ ] - =：翻页\n　· Esc：关掉候选框",
        "preview": "预览效果:",
        "dict_path": "当前主词库:",
        "change_dict": "更改",
        "import_prof": "导入配置",
        "export_prof": "导出配置",
        "enable_learn": "记录使用频率 (越常用越靠前)",
        "learn_tip": "注：学习数据保存在独立文件中，不会修改原 txt",
        "clear_learn": "清除使用频率记录",
        "reset_skin": "还原默认皮肤",
        "disable_pwd": "密码框/敏感输入框禁用补全",
        "save_btn": "保存并应用",
        "reset_btn": "还原默认设置",
        "menu_set": "设置",
        "menu_quit": "退出",
        "menu_pause": "暂停",
        "menu_resume": "恢复",
        "custom_skin_group": "自定义皮肤",
        "skin_bg": "背景",
        "skin_hl_bg": "高亮背景",
        "skin_hl_text": "高亮文字",
        "skin_text": "文字",
        "hl_size": "高亮大小:",
        "status_running": "运行中",
        "status_stopped": "已停止",
        "custom_words_group": "自定义词汇",
        "custom_word_placeholder": "输入单词，按 Enter 添加",
        "clear_custom_words": "清除全部自定义词汇",
        "invalid_word_title": "无效单词",
        "invalid_word_msg": "请输入纯英文字母的单词。",
        "confirm_clear_custom_msg": "确定清除所有自定义词汇吗？",
        "confirm_clear_learn_msg": "确定要清除所有的使用频率记录吗？",
        "confirm_reset_skin_msg": "确定要还原默认皮肤吗？",
        "confirm_reset_title": "确认",
        "confirm_reset_msg": "确定要还原默认设置吗？",
        "enable_typo": "记录拼错单词 (在模糊匹配下)",
        "typo_threshold": "拼错超过以下次数时自动纠正:",
        "typo_help": "注：选中了非开头匹配的词即为拼错，达到次数后下次直接推荐正确词。",
        "clear_typo": "清除全部拼写纠正记录",
        "confirm_clear_typo_msg": "确定要清除所有的拼写纠正记录吗？",
        "typo_times": "{n} 次",
        "dict_loading": "正在加载词库…",
        "dict_loaded": "词库已加载完成：{n} 个单词（用时 {s} 秒）",
        "dict_load_failed": "词库加载失败：{msg}",
        "confirm_close_save": "设置有改动还没保存，要现在保存吗？",
        "close_save": "保存",
        "close_no_save": "不保存",
        "cancel": "取消",
        "group_input": "输入与上屏",
        "group_compat": "兼容与翻页",
        "group_priv": "敏感输入",
        "yes": "是",
        "no": "否",
        "skin_win11": "Windows 11",
        "skin_win10_new": "Win10 新版",
        "skin_win10_old": "Win10 兼容版",
        "skin_custom": "自定义皮肤",
        "dlg_choose_dict": "选择词库文件",
        "dlg_import": "导入配置",
        "dlg_export": "导出配置",
        "dlg_ok": "成功",
        "dlg_err": "错误",
        "msg_import_ok": "配置导入成功！",
        "msg_export_ok": "配置导出成功！",
        "msg_import_fail": "导入失败: {e}",
        "msg_export_fail": "导出失败: {e}",
        "hotkey_click": "点击录制快捷键",
        "hotkey_press": "请按下快捷键...",
        "power_tip": "停止/启动",
        "delete_tip": "删除",
        "filter_txt": "文本文件 (*.txt);;所有文件 (*)",
        "filter_profile": "配置文件 (*.json);;所有文件 (*)",
        "msg_import_invalid": "所选文件不是有效的配置文件。",
        "dict_err_missing": "词库文件不存在: {path}",
        "dict_err_read": "读取主词库失败: {msg}",
        "already_running": "EnglishAutoComplete 已在运行中。",
        "dict_missing_title": "词库缺失",
        "dict_missing_msg": "未找到词库文件，自动补全功能将不可用。\n\n{err}\n\n请把 20k.txt（或 data/20k.txt）放到程序所在目录下，或在设置中重新选择词库。",
    },
    "en": {
        "title": "EnglishAutoComplete - Settings",
        "tab_gen": "General",
        "tab_ui": "Appearance",
        "tab_dict": "Dictionary & Profile",
        "tab_typo": "Typo Correction",
        "tab_priv": "Privacy",
        "lang": "Language:",
        "autostart": "Start with Windows",
        "delay": "Trigger Delay(ms):",
        "min_len": "Min Word Length:",
        "max_res": "Max Candidates:",
        "add_space": "Add Space after completion",
        "enter_space": "Add Space after Enter",
        "force_case": "Force proper-noun casing (e.g. English)",
        "fuzzy": "Enable Fuzzy Match (Typo correction)",
        "block_short": "Filter out words with length ≤ 2",
        "undo_cap": "Smart Undo (Press Backspace after completion to restore)",
        "skip_ime": "Pause when IME is active",
        "smart_case": "Smart Case (Follow Shift/CapsLock)",
        "page_bracket": "Use [ ] keys to page",
        "page_minus": "Use - = keys to page",
        "pause_hotkey": "Pause/Resume Hotkey:",
        "ui_style": "UI Style:",
        "font_size": "Font Size:",
        "box_size": "Box Size:",
        "doc_btn": "Help",
        "doc_title": "Quick Help",
        "doc_text": "EnglishAutoComplete is a local English word autocomplete tool for Windows 10/11.\nThe smart undo feature still has bugs.\n\nBasics:\n1. Type English; once the length is reached, the candidate box pops up.\n2. Pick a word:\n   · 1-9: pick the matching word\n   · Tab: pick the highlighted word\n   · Space: pick and add a space\n   · Up/Down: move the highlight\n   · [ ] - =: turn pages\n   · Esc: close the candidate box",
        "preview": "Preview:",
        "dict_path": "Current Dict:",
        "change_dict": "Change",
        "import_prof": "Import Config",
        "export_prof": "Export Config",
        "enable_learn": "Learn Frequency",
        "learn_tip": "Note: Saved in a separate file, original txt untouched",
        "clear_learn": "Clear Learn Data",
        "reset_skin": "Reset Default Skin",
        "disable_pwd": "Disable in password fields",
        "save_btn": "Save & Apply",
        "reset_btn": "Restore Defaults",
        "menu_set": "Settings",
        "menu_quit": "Quit",
        "menu_pause": "Pause",
        "menu_resume": "Resume",
        "custom_skin_group": "Custom Skin",
        "skin_bg": "Background",
        "skin_hl_bg": "Highlight BG",
        "skin_hl_text": "Highlight Text",
        "skin_text": "Text",
        "hl_size": "Highlight Size:",
        "status_running": "Running",
        "status_stopped": "Stopped",
        "custom_words_group": "Custom Words",
        "custom_word_placeholder": "Type a word, press Enter to add",
        "clear_custom_words": "Clear All Custom Words",
        "invalid_word_title": "Invalid Word",
        "invalid_word_msg": "Please enter a word with English letters only.",
        "confirm_clear_custom_msg": "Are you sure to clear all custom words?",
        "confirm_clear_learn_msg": "Are you sure to clear all learn frequency data?",
        "confirm_reset_skin_msg": "Are you sure to reset to default skin?",
        "confirm_reset_title": "Confirm",
        "confirm_reset_msg": "Are you sure to restore default settings?",
        "enable_typo": "Record misspelled words (in fuzzy match)",
        "typo_threshold": "Auto-correct when misspelled more than:",
        "typo_help": "Note: Selecting a word that doesn't start with your input counts as a typo.",
        "clear_typo": "Clear All Typo Records",
        "confirm_clear_typo_msg": "Are you sure to clear all typo records?",
        "typo_times": "{n} times",
        "dict_loading": "Loading dictionary…",
        "dict_loaded": "Dictionary loaded: {n} words ({s}s)",
        "dict_load_failed": "Failed to load dictionary: {msg}",
        "confirm_close_save": "You have unsaved changes. Save them now?",
        "close_save": "Save",
        "close_no_save": "Don't Save",
        "cancel": "Cancel",
        "group_input": "Input & Commit",
        "group_compat": "Compatibility & Paging",
        "group_priv": "Sensitive Input",
        "yes": "Yes",
        "no": "No",
        "skin_win11": "Windows 11",
        "skin_win10_new": "Win10 New",
        "skin_win10_old": "Win10 Compatible",
        "skin_custom": "Custom Skin",
        "dlg_choose_dict": "Select Dictionary File",
        "dlg_import": "Import Config",
        "dlg_export": "Export Config",
        "dlg_ok": "Success",
        "dlg_err": "Error",
        "msg_import_ok": "Configuration imported successfully!",
        "msg_export_ok": "Configuration exported successfully!",
        "msg_import_fail": "Import failed: {e}",
        "msg_export_fail": "Export failed: {e}",
        "hotkey_click": "Click to record a hotkey",
        "hotkey_press": "Press the hotkey...",
        "power_tip": "Stop/Start",
        "delete_tip": "Delete",
        "filter_txt": "Text files (*.txt);;All files (*)",
        "filter_profile": "Config files (*.json);;All files (*)",
        "msg_import_invalid": "The selected file is not a valid config file.",
        "dict_err_missing": "Dictionary file not found: {path}",
        "dict_err_read": "Failed to read dictionary: {msg}",
        "already_running": "EnglishAutoComplete is already running.",
        "dict_missing_title": "Dictionary Missing",
        "dict_missing_msg": "Dictionary file not found, autocomplete is unavailable.\n\n{err}\n\nPut 20k.txt (or data/20k.txt) next to the program, or choose a dictionary in Settings.",
    },
}

# 其余语言：只写和英文不同的地方，其余键统一用英文补齐（以后漏键也不会 KeyError）
LANG_DICT["ja"] = {**LANG_DICT["en"], **{
        "title": "EnglishAutoComplete - 設定",
        "tab_gen": "一般と動作",
        "tab_ui": "外観とスキン",
        "tab_dict": "辞書と設定",
        "tab_typo": "スペル修正",
        "tab_priv": "プライバシー",
        "lang": "表示言語:",
        "autostart": "Windows 起動時に自動起動",
        "delay": "表示遅延 (ms):",
        "min_len": "最小入力文字数:",
        "max_res": "最大候補数:",
        "add_space": "確定後にスペースを自動挿入",
        "enter_space": "Enter 確定後にスペースを挿入",
        "force_case": "固有名詞を語表の表記にする（例：English）",
        "fuzzy": "あいまい検索を有効化（スペル修正）",
        "block_short": "長さ 2 以下の単語を除外",
        "undo_cap": "スマート取り消し（確定後に Backspace で元に戻す）",
        "skip_ime": "IME 使用中は補完を一時停止",
        "smart_case": "スマート大文字（Shift/CapsLock に追従）",
        "page_bracket": "[ ] キーでページ切替",
        "page_minus": "- = キーでページ切替",
        "pause_hotkey": "一時停止/再開ホットキー:",
        "ui_style": "候補ウィンドウのスキン:",
        "font_size": "文字サイズ:",
        "box_size": "枠サイズ:",
        "doc_btn": "ヘルプ",
        "doc_title": "クイックヘルプ",
        "doc_text": "EnglishAutoComplete は Windows 10/11 向けのローカル英語単語補完ツールです。\nスマート取り消し機能にはまだバグがあります。\n\n基本操作：\n1. 英語を入力し、長さに達すると候補ウィンドウが出ます。\n2. 単語を選ぶ：\n　· 数字 1-9：対応する単語を選ぶ\n　· Tab：ハイライト中の単語を選ぶ\n　· スペース：選んで自動でスペースを付ける\n　· ↑ ↓：ハイライトを移動\n　· [ ] - =：ページ送り\n　· Esc：候補ウィンドウを閉じる",
        "preview": "プレビュー:",
        "dict_path": "現在の辞書:",
        "change_dict": "変更",
        "import_prof": "設定をインポート",
        "export_prof": "設定をエクスポート",
        "enable_learn": "使用頻度を記録（よく使う順に表示）",
        "learn_tip": "注：学習データは別ファイルに保存され、元の txt は変更されません",
        "clear_learn": "使用頻度の記録を消去",
        "reset_skin": "既定のスキンに戻す",
        "disable_pwd": "パスワード欄では補完しない",
        "save_btn": "保存して適用",
        "reset_btn": "既定に戻す",
        "menu_set": "設定",
        "menu_quit": "終了",
        "menu_pause": "一時停止",
        "menu_resume": "再開",
        "custom_skin_group": "カスタムスキン",
        "skin_bg": "背景",
        "skin_hl_bg": "ハイライト背景",
        "skin_hl_text": "ハイライト文字",
        "skin_text": "文字",
        "hl_size": "ハイライトサイズ:",
        "status_running": "実行中",
        "status_stopped": "停止中",
        "custom_words_group": "カスタム単語",
        "custom_word_placeholder": "単語を入力して Enter で追加",
        "clear_custom_words": "カスタム単語をすべて削除",
        "invalid_word_title": "無効な単語",
        "invalid_word_msg": "英字のみの単語を入力してください。",
        "confirm_clear_custom_msg": "すべてのカスタム単語を削除しますか？",
        "confirm_clear_learn_msg": "使用頻度の記録をすべて削除しますか？",
        "confirm_reset_skin_msg": "既定のスキンに戻しますか？",
        "confirm_reset_title": "確認",
        "confirm_reset_msg": "既定の設定に戻しますか？",
        "enable_typo": "誤入力した単語を記録（あいまい検索時）",
        "typo_threshold": "誤入力がこの回数を超えたら自動修正:",
        "typo_help": "注：入力と先頭が一致しない単語を選ぶと誤入力として記録されます。",
        "clear_typo": "スペル修正の記録をすべて削除",
        "confirm_clear_typo_msg": "スペル修正の記録をすべて削除しますか？",
        "typo_times": "{n} 回",
        "dict_loading": "辞書を読み込み中…",
        "dict_loaded": "辞書の読み込み完了：{n} 語（{s} 秒）",
        "dict_load_failed": "辞書の読み込みに失敗：{msg}",
        "confirm_close_save": "保存されていない変更があります。保存しますか？",
        "close_save": "保存",
        "close_no_save": "保存しない",
        "cancel": "キャンセル",
        "group_input": "入力と確定",
        "group_compat": "互換性とページ切替",
        "group_priv": "機密入力",
        "yes": "はい",
        "no": "いいえ",
        "skin_win11": "Windows 11",
        "skin_win10_new": "Win10 新版",
        "skin_win10_old": "Win10 互換版",
        "skin_custom": "カスタムスキン",
        "dlg_choose_dict": "辞書ファイルを選択",
        "dlg_import": "設定をインポート",
        "dlg_export": "設定をエクスポート",
        "dlg_ok": "成功",
        "dlg_err": "エラー",
        "msg_import_ok": "設定をインポートしました！",
        "msg_export_ok": "設定をエクスポートしました！",
        "msg_import_fail": "インポートに失敗: {e}",
        "msg_export_fail": "エクスポートに失敗: {e}",
        "hotkey_click": "クリックして記録",
        "hotkey_press": "キーを押してください…",
        "power_tip": "停止/開始",
        "delete_tip": "削除",
        "filter_txt": "テキストファイル (*.txt);;すべてのファイル (*)",
        "filter_profile": "設定ファイル (*.json);;すべてのファイル (*)",
        "msg_import_invalid": "選択したファイルは有効な設定ファイルではありません。",
        "dict_err_missing": "辞書ファイルが見つかりません: {path}",
        "dict_err_read": "辞書の読み込みに失敗: {msg}",
        "already_running": "EnglishAutoComplete は既に実行中です。",
        "dict_missing_title": "辞書が見つかりません",
        "dict_missing_msg": "辞書ファイルが見つからないため、自動補完は使用できません。\n\n{err}\n\n20k.txt（または data/20k.txt）をプログラムのフォルダに置くか、設定で辞書を選び直してください。",
}}
LANG_DICT["ko"] = {**LANG_DICT["en"], **{
        "title": "EnglishAutoComplete - 설정",
        "tab_gen": "일반 및 동작",
        "tab_ui": "모양 및 스킨",
        "tab_dict": "사전 및 설정",
        "tab_typo": "철자 교정",
        "tab_priv": "개인정보",
        "lang": "인터페이스 언어:",
        "autostart": "Windows 시작 시 자동 실행",
        "delay": "표시 지연(ms):",
        "min_len": "최소 입력 길이:",
        "max_res": "최대 후보 수:",
        "add_space": "확정 후 자동으로 공백 추가",
        "enter_space": "Enter 확정 후 공백 추가",
        "force_case": "고유 명사를 표 표기로 표시(예: English)",
        "fuzzy": "퍼지 매칭 사용(철자 교정)",
        "block_short": "길이 2 이하 단어 제외",
        "undo_cap": "스마트 실행 취소(확정 후 Backspace로 복원)",
        "skip_ime": "IME 사용 중 자동완성 일시 중지",
        "smart_case": "스마트 대소문자(Shift/CapsLock 따름)",
        "page_bracket": "[ ] 키로 페이지 이동",
        "page_minus": "- = 키로 페이지 이동",
        "pause_hotkey": "일시정지/재개 단축키:",
        "ui_style": "후보창 스킨:",
        "font_size": "글꼴 크기:",
        "box_size": "테두리 크기:",
        "doc_btn": "도움말",
        "doc_title": "빠른 도움말",
        "doc_text": "EnglishAutoComplete는 Windows 10/11용 로컬 영어 단어 자동 완성 도구입니다.\n스마트 실행 취소 기능에는 아직 버그가 있습니다.\n\n기본 조작：\n1. 영어를 입력하고 길이에 도달하면 후보 창이 뜹니다.\n2. 단어 선택：\n　· 숫자 1-9: 해당 단어 선택\n　· Tab: 강조된 단어 선택\n　· 스페이스: 선택 후 자동으로 공백 추가\n　· ↑ ↓: 강조 이동\n　· [ ] - =: 페이지 넘김\n　· Esc: 후보 창 닫기",
        "preview": "미리보기:",
        "dict_path": "현재 사전:",
        "change_dict": "변경",
        "import_prof": "설정 가져오기",
        "export_prof": "설정 내보내기",
        "enable_learn": "사용 빈도 기록(자주 쓰는 순)",
        "learn_tip": "참고: 학습 데이터는 별도 파일에 저장되며 원본 txt는 수정되지 않습니다",
        "clear_learn": "사용 빈도 기록 지우기",
        "reset_skin": "기본 스킨으로 되돌리기",
        "disable_pwd": "비밀번호 입력란에서 자동완성 사용 안 함",
        "save_btn": "저장 및 적용",
        "reset_btn": "기본값 복원",
        "menu_set": "설정",
        "menu_quit": "종료",
        "menu_pause": "일시정지",
        "menu_resume": "재개",
        "custom_skin_group": "사용자 스킨",
        "skin_bg": "배경",
        "skin_hl_bg": "강조 배경",
        "skin_hl_text": "강조 글자",
        "skin_text": "글자",
        "hl_size": "강조 크기:",
        "status_running": "실행 중",
        "status_stopped": "중지됨",
        "custom_words_group": "사용자 단어",
        "custom_word_placeholder": "단어를 입력하고 Enter로 추가",
        "clear_custom_words": "모든 사용자 단어 삭제",
        "invalid_word_title": "잘못된 단어",
        "invalid_word_msg": "영문자만으로 된 단어를 입력하세요.",
        "confirm_clear_custom_msg": "모든 사용자 단어를 삭제할까요?",
        "confirm_clear_learn_msg": "모든 사용 빈도 기록을 삭제할까요?",
        "confirm_reset_skin_msg": "기본 스킨으로 되돌릴까요?",
        "confirm_reset_title": "확인",
        "confirm_reset_msg": "기본 설정으로 복원할까요?",
        "enable_typo": "오입력 단어 기록(퍼지 매칭 시)",
        "typo_threshold": "오입력이 다음 횟수를 넘으면 자동 교정:",
        "typo_help": "참고: 입력과 앞부분이 다른 단어를 고르면 오입력으로 기록됩니다.",
        "clear_typo": "모든 철자 교정 기록 삭제",
        "confirm_clear_typo_msg": "모든 철자 교정 기록을 삭제할까요?",
        "typo_times": "{n}회",
        "dict_loading": "사전 불러오는 중…",
        "dict_loaded": "사전 로드 완료: {n}개 단어({s}초)",
        "dict_load_failed": "사전 로드 실패: {msg}",
        "confirm_close_save": "저장하지 않은 변경이 있습니다. 지금 저장할까요?",
        "close_save": "저장",
        "close_no_save": "저장 안 함",
        "cancel": "취소",
        "group_input": "입력 및 확정",
        "group_compat": "호환 및 페이지 이동",
        "group_priv": "민감 입력",
        "yes": "예",
        "no": "아니요",
        "skin_win11": "Windows 11",
        "skin_win10_new": "Win10 신 버전",
        "skin_win10_old": "Win10 호환 버전",
        "skin_custom": "사용자 스킨",
        "dlg_choose_dict": "사전 파일 선택",
        "dlg_import": "설정 가져오기",
        "dlg_export": "설정 내보내기",
        "dlg_ok": "성공",
        "dlg_err": "오류",
        "msg_import_ok": "설정을 가져왔습니다!",
        "msg_export_ok": "설정을 내보냈습니다!",
        "msg_import_fail": "가져오기 실패: {e}",
        "msg_export_fail": "내보내기 실패: {e}",
        "hotkey_click": "클릭하여 기록",
        "hotkey_press": "키를 누르세요…",
        "power_tip": "중지/시작",
        "delete_tip": "삭제",
        "filter_txt": "텍스트 파일 (*.txt);;모든 파일 (*)",
        "filter_profile": "설정 파일 (*.json);;모든 파일 (*)",
        "msg_import_invalid": "선택한 파일이 올바른 설정 파일이 아닙니다.",
        "dict_err_missing": "사전 파일이 없습니다: {path}",
        "dict_err_read": "사전 읽기 실패: {msg}",
        "already_running": "EnglishAutoComplete이(가) 이미 실행 중입니다.",
        "dict_missing_title": "사전 없음",
        "dict_missing_msg": "사전 파일을 찾을 수 없어 자동완성을 사용할 수 없습니다.\n\n{err}\n\n20k.txt(또는 data/20k.txt)를 프로그램 폴더에 넣거나 설정에서 사전을 다시 선택하세요.",
}}
LANG_DICT["fr"] = {**LANG_DICT["en"], **{
        "title": "EnglishAutoComplete - Paramètres",
        "tab_gen": "Général",
        "tab_ui": "Apparence",
        "tab_dict": "Dictionnaire",
        "tab_typo": "Correction",
        "tab_priv": "Confidentialité",
        "lang": "Langue :",
        "autostart": "Démarrer avec Windows",
        "delay": "Délai (ms) :",
        "min_len": "Longueur minimale :",
        "max_res": "Candidats max :",
        "add_space": "Ajouter un espace après validation",
        "enter_space": "Ajouter un espace après Entrée",
        "force_case": "Forcer la casse des noms propres (ex. English)",
        "fuzzy": "Correspondance approchée (correction)",
        "block_short": "Ignorer les mots de 2 lettres ou moins",
        "undo_cap": "Annulation intelligente (Retour arrière après validation)",
        "skip_ime": "Pause quand un IME est actif",
        "smart_case": "Casse intelligente (suit Maj/Verr. Maj)",
        "page_bracket": "Touches [ ] pour paginer",
        "page_minus": "Touches - = pour paginer",
        "pause_hotkey": "Raccourci pause/reprise :",
        "ui_style": "Style de la fenêtre :",
        "font_size": "Taille du texte :",
        "box_size": "Taille du cadre :",
        "doc_btn": "Aide",
        "doc_title": "Aide rapide",
        "doc_text": "EnglishAutoComplete est un outil local d'autocomplétion de mots anglais pour Windows 10/11.\nLa fonction d'annulation intelligente a encore des bugs.\n\nUtilisation :\n1. Tapez un mot anglais ; la fenêtre de suggestions apparaît dès que la longueur est atteinte.\n2. Choisir un mot :\n　· 1-9 : choisir le mot correspondant\n　· Tab : choisir le mot surligné\n　· Espace : choisir et ajouter une espace\n　· ↑ ↓ : déplacer le surlignage\n　· [ ] - = : tourner les pages\n　· Échap : fermer la fenêtre",
        "preview": "Aperçu :",
        "dict_path": "Dictionnaire actuel :",
        "change_dict": "Changer",
        "import_prof": "Importer la configuration",
        "export_prof": "Exporter la configuration",
        "enable_learn": "Mémoriser la fréquence d'usage",
        "learn_tip": "Remarque : données enregistrées à part, le txt d'origine n'est pas modifié",
        "clear_learn": "Effacer les fréquences",
        "reset_skin": "Rétablir le thème par défaut",
        "disable_pwd": "Désactiver dans les champs mot de passe",
        "save_btn": "Enregistrer",
        "reset_btn": "Rétablir les valeurs par défaut",
        "menu_set": "Paramètres",
        "menu_quit": "Quitter",
        "menu_pause": "Pause",
        "menu_resume": "Reprendre",
        "custom_skin_group": "Thème personnalisé",
        "skin_bg": "Fond",
        "skin_hl_bg": "Fond surligné",
        "skin_hl_text": "Texte surligné",
        "skin_text": "Texte",
        "hl_size": "Taille du surlignage :",
        "status_running": "En marche",
        "status_stopped": "Arrêté",
        "custom_words_group": "Mots personnalisés",
        "custom_word_placeholder": "Saisissez un mot, Entrée pour ajouter",
        "clear_custom_words": "Effacer tous les mots personnalisés",
        "invalid_word_title": "Mot invalide",
        "invalid_word_msg": "Entrez un mot composé uniquement de lettres anglaises.",
        "confirm_clear_custom_msg": "Effacer tous les mots personnalisés ?",
        "confirm_clear_learn_msg": "Effacer toutes les fréquences d'usage ?",
        "confirm_reset_skin_msg": "Rétablir le thème par défaut ?",
        "confirm_reset_title": "Confirmer",
        "confirm_reset_msg": "Rétablir les paramètres par défaut ?",
        "enable_typo": "Enregistrer les fautes de frappe (correspondance approchée)",
        "typo_threshold": "Correction auto après plus de :",
        "typo_help": "Remarque : choisir un mot ne commençant pas par votre saisie compte comme une faute.",
        "clear_typo": "Effacer toutes les corrections",
        "confirm_clear_typo_msg": "Effacer toutes les corrections de frappe ?",
        "typo_times": "{n} fois",
        "dict_loading": "Chargement du dictionnaire…",
        "dict_loaded": "Dictionnaire chargé : {n} mots ({s} s)",
        "dict_load_failed": "Échec du chargement : {msg}",
        "confirm_close_save": "Des modifications ne sont pas enregistrées. Enregistrer maintenant ?",
        "close_save": "Enregistrer",
        "close_no_save": "Ne pas enregistrer",
        "cancel": "Annuler",
        "group_input": "Saisie et validation",
        "group_compat": "Compatibilité et pagination",
        "group_priv": "Saisie sensible",
        "yes": "Oui",
        "no": "Non",
        "skin_win11": "Windows 11",
        "skin_win10_new": "Win10 récent",
        "skin_win10_old": "Win10 compatible",
        "skin_custom": "Thème personnalisé",
        "dlg_choose_dict": "Choisir le dictionnaire",
        "dlg_import": "Importer la configuration",
        "dlg_export": "Exporter la configuration",
        "dlg_ok": "Succès",
        "dlg_err": "Erreur",
        "msg_import_ok": "Configuration importée !",
        "msg_export_ok": "Configuration exportée !",
        "msg_import_fail": "Échec de l'import : {e}",
        "msg_export_fail": "Échec de l'export : {e}",
        "hotkey_click": "Cliquez pour enregistrer",
        "hotkey_press": "Appuyez sur le raccourci…",
        "power_tip": "Arrêter/Démarrer",
        "delete_tip": "Supprimer",
        "filter_txt": "Fichiers texte (*.txt);;Tous les fichiers (*)",
        "filter_profile": "Fichiers de configuration (*.json);;Tous les fichiers (*)",
        "msg_import_invalid": "Le fichier sélectionné n'est pas une configuration valide.",
        "dict_err_missing": "Fichier de dictionnaire introuvable : {path}",
        "dict_err_read": "Échec de lecture du dictionnaire : {msg}",
        "already_running": "EnglishAutoComplete est déjà en cours d'exécution.",
        "dict_missing_title": "Dictionnaire introuvable",
        "dict_missing_msg": "Fichier de dictionnaire introuvable, l'autocomplétion est indisponible.\n\n{err}\n\nPlacez 20k.txt (ou data/20k.txt) dans le dossier du programme, ou choisissez un dictionnaire dans les paramètres.",
}}
LANG_DICT["de"] = {**LANG_DICT["en"], **{
        "title": "EnglishAutoComplete - Einstellungen",
        "tab_gen": "Allgemein",
        "tab_ui": "Darstellung",
        "tab_dict": "Wörterbuch",
        "tab_typo": "Korrektur",
        "tab_priv": "Datenschutz",
        "lang": "Sprache:",
        "autostart": "Mit Windows starten",
        "delay": "Verzögerung (ms):",
        "min_len": "Mindestlänge:",
        "max_res": "Max. Vorschläge:",
        "add_space": "Leerzeichen nach Übernahme einfügen",
        "enter_space": "Leerzeichen nach Enter einfügen",
        "force_case": "Eigennamen-Schreibweise erzwingen (z. B. English)",
        "fuzzy": "Unscharfe Suche (Korrektur)",
        "block_short": "Wörter mit Länge ≤ 2 ausblenden",
        "undo_cap": "Intelligentes Rückgängig (Backspace nach Übernahme)",
        "skip_ime": "Bei aktivem IME pausieren",
        "smart_case": "Intelligente Groß-/Kleinschreibung",
        "page_bracket": "Seitenwechsel mit [ ]",
        "page_minus": "Seitenwechsel mit - =",
        "pause_hotkey": "Hotkey Pause/Fortsetzen:",
        "ui_style": "Skin des Vorschlagsfensters:",
        "font_size": "Schriftgröße:",
        "box_size": "Rahmengröße:",
        "doc_btn": "Hilfe",
        "doc_title": "Kurzhilfe",
        "doc_text": "EnglishAutoComplete ist ein lokales Auto-Vervollständigungswerkzeug für englische Wörter unter Windows 10/11.\nDie intelligente Rückgängig-Funktion hat noch Fehler.\n\nGrundbedienung:\n1. Englisch tippen; ab der eingestellten Länge erscheint das Kandidatenfenster.\n2. Wort wählen:\n　· 1-9: passendes Wort wählen\n　· Tab: hervorgehobenes Wort wählen\n　· Leertaste: wählen und automatisch ein Leerzeichen anhängen\n　· ↑ ↓: Hervorhebung verschieben\n　· [ ] - =: umblättern\n　· Esc: Kandidatenfenster schließen",
        "preview": "Vorschau:",
        "dict_path": "Aktuelles Wörterbuch:",
        "change_dict": "Ändern",
        "import_prof": "Konfiguration importieren",
        "export_prof": "Konfiguration exportieren",
        "enable_learn": "Nutzungshäufigkeit lernen",
        "learn_tip": "Hinweis: separat gespeichert, die Original-txt bleibt unverändert",
        "clear_learn": "Häufigkeitsdaten löschen",
        "reset_skin": "Standard-Skin wiederherstellen",
        "disable_pwd": "In Passwortfeldern deaktivieren",
        "save_btn": "Speichern & Anwenden",
        "reset_btn": "Standard wiederherstellen",
        "menu_set": "Einstellungen",
        "menu_quit": "Beenden",
        "menu_pause": "Pause",
        "menu_resume": "Fortsetzen",
        "custom_skin_group": "Eigener Skin",
        "skin_bg": "Hintergrund",
        "skin_hl_bg": "Markierung",
        "skin_hl_text": "Markierter Text",
        "skin_text": "Text",
        "hl_size": "Markierungsgröße:",
        "status_running": "Läuft",
        "status_stopped": "Gestoppt",
        "custom_words_group": "Eigene Wörter",
        "custom_word_placeholder": "Wort eingeben, Enter zum Hinzufügen",
        "clear_custom_words": "Alle eigene Wörter löschen",
        "invalid_word_title": "Ungültiges Wort",
        "invalid_word_msg": "Bitte nur englische Buchstaben eingeben.",
        "confirm_clear_custom_msg": "Alle eigenen Wörter löschen?",
        "confirm_clear_learn_msg": "Alle Häufigkeitsdaten löschen?",
        "confirm_reset_skin_msg": "Standard-Skin wiederherstellen?",
        "confirm_reset_title": "Bestätigen",
        "confirm_reset_msg": "Standard-Einstellungen wiederherstellen?",
        "enable_typo": "Fehleingaben aufzeichnen (bei unscharfer Suche)",
        "typo_threshold": "Automatisch korrigieren ab:",
        "typo_help": "Hinweis: Ein Wort ohne passenden Anfang gilt als Fehleingabe.",
        "clear_typo": "Alle Korrekturdaten löschen",
        "confirm_clear_typo_msg": "Alle Korrekturdaten löschen?",
        "typo_times": "{n} Mal",
        "dict_loading": "Wörterbuch wird geladen…",
        "dict_loaded": "Wörterbuch geladen: {n} Wörter ({s} s)",
        "dict_load_failed": "Laden fehlgeschlagen: {msg}",
        "confirm_close_save": "Es gibt ungespeicherte Änderungen. Jetzt speichern?",
        "close_save": "Speichern",
        "close_no_save": "Nicht speichern",
        "cancel": "Abbrechen",
        "group_input": "Eingabe & Übernahme",
        "group_compat": "Kompatibilität & Seitenwechsel",
        "group_priv": "Sensible Eingabe",
        "yes": "Ja",
        "no": "Nein",
        "skin_win11": "Windows 11",
        "skin_win10_new": "Win10 neu",
        "skin_win10_old": "Win10 kompatibel",
        "skin_custom": "Eigener Skin",
        "dlg_choose_dict": "Wörterbuch wählen",
        "dlg_import": "Konfiguration importieren",
        "dlg_export": "Konfiguration exportieren",
        "dlg_ok": "Erfolg",
        "dlg_err": "Fehler",
        "msg_import_ok": "Konfiguration importiert!",
        "msg_export_ok": "Konfiguration exportiert!",
        "msg_import_fail": "Import fehlgeschlagen: {e}",
        "msg_export_fail": "Export fehlgeschlagen: {e}",
        "hotkey_click": "Zum Aufnehmen klicken",
        "hotkey_press": "Hotkey drücken…",
        "power_tip": "Stoppen/Starten",
        "delete_tip": "Löschen",
        "filter_txt": "Textdateien (*.txt);;Alle Dateien (*)",
        "filter_profile": "Konfigurationsdateien (*.json);;Alle Dateien (*)",
        "msg_import_invalid": "Die gewählte Datei ist keine gültige Konfigurationsdatei.",
        "dict_err_missing": "Wörterbuchdatei nicht gefunden: {path}",
        "dict_err_read": "Wörterbuch konnte nicht gelesen werden: {msg}",
        "already_running": "EnglishAutoComplete läuft bereits.",
        "dict_missing_title": "Wörterbuch fehlt",
        "dict_missing_msg": "Wörterbuchdatei nicht gefunden, Autovervollständigung nicht verfügbar.\n\n{err}\n\nBitte 20k.txt (oder data/20k.txt) in den Programmordner legen oder in den Einstellungen wählen.",
}}
LANG_DICT["es"] = {**LANG_DICT["en"], **{
        "title": "EnglishAutoComplete - Ajustes",
        "tab_gen": "General",
        "tab_ui": "Apariencia",
        "tab_dict": "Diccionario",
        "tab_typo": "Corrección",
        "tab_priv": "Privacidad",
        "lang": "Idioma:",
        "autostart": "Iniciar con Windows",
        "delay": "Retardo (ms):",
        "min_len": "Longitud mínima:",
        "max_res": "Máx. candidatos:",
        "add_space": "Añadir espacio tras completar",
        "enter_space": "Añadir espacio tras Enter",
        "force_case": "Forzar mayúsculas de nombres propios (p. ej. English)",
        "fuzzy": "Coincidencia difusa (corrección)",
        "block_short": "Ocultar palabras de ≤ 2 letras",
        "undo_cap": "Deshacer inteligente (Retroceso tras completar)",
        "skip_ime": "Pausar con IME activo",
        "smart_case": "Mayúsculas inteligentes (sigue Shift/Bloq Mayús)",
        "page_bracket": "Teclas [ ] para paginar",
        "page_minus": "Teclas - = para paginar",
        "pause_hotkey": "Atajo pausar/reanudar:",
        "ui_style": "Estilo de la ventana:",
        "font_size": "Tamaño de letra:",
        "box_size": "Tamaño del marco:",
        "doc_btn": "Ayuda",
        "doc_title": "Ayuda rápida",
        "doc_text": "EnglishAutoComplete es una herramienta local de autocompletado de palabras en inglés para Windows 10/11.\nLa función de deshacer inteligente todavía tiene errores.\n\nUso básico:\n1. Escribe en inglés; al alcanzar la longitud aparece la ventana de candidatos.\n2. Elegir palabra:\n　· 1-9: elegir la palabra correspondiente\n　· Tab: elegir la palabra resaltada\n　· Espacio: elegir y añadir un espacio\n　· ↑ ↓: mover el resaltado\n　· [ ] - =: pasar de página\n　· Esc: cerrar la ventana",
        "preview": "Vista previa:",
        "dict_path": "Diccionario actual:",
        "change_dict": "Cambiar",
        "import_prof": "Importar configuración",
        "export_prof": "Exportar configuración",
        "enable_learn": "Aprender frecuencia de uso",
        "learn_tip": "Nota: se guarda aparte, el txt original no se modifica",
        "clear_learn": "Borrar datos de uso",
        "reset_skin": "Restaurar skin por defecto",
        "disable_pwd": "Desactivar en campos de contraseña",
        "save_btn": "Guardar y aplicar",
        "reset_btn": "Restaurar valores",
        "menu_set": "Ajustes",
        "menu_quit": "Salir",
        "menu_pause": "Pausar",
        "menu_resume": "Reanudar",
        "custom_skin_group": "Skin personalizado",
        "skin_bg": "Fondo",
        "skin_hl_bg": "Fondo resaltado",
        "skin_hl_text": "Texto resaltado",
        "skin_text": "Texto",
        "hl_size": "Tamaño del resaltado:",
        "status_running": "En marcha",
        "status_stopped": "Detenido",
        "custom_words_group": "Palabras personalizadas",
        "custom_word_placeholder": "Escribe una palabra y pulsa Enter",
        "clear_custom_words": "Borrar todas las palabras",
        "invalid_word_title": "Palabra inválida",
        "invalid_word_msg": "Introduce solo letras inglesas.",
        "confirm_clear_custom_msg": "¿Borrar todas las palabras personalizadas?",
        "confirm_clear_learn_msg": "¿Borrar todos los datos de frecuencia?",
        "confirm_reset_skin_msg": "¿Restaurar el skin por defecto?",
        "confirm_reset_title": "Confirmar",
        "confirm_reset_msg": "¿Restaurar los ajustes por defecto?",
        "enable_typo": "Registrar errores (con coincidencia difusa)",
        "typo_threshold": "Corregir automáticamente tras:",
        "typo_help": "Nota: elegir una palabra que no empiece por lo escrito cuenta como error.",
        "clear_typo": "Borrar todos los registros de corrección",
        "confirm_clear_typo_msg": "¿Borrar todos los registros de corrección?",
        "typo_times": "{n} veces",
        "dict_loading": "Cargando diccionario…",
        "dict_loaded": "Diccionario cargado: {n} palabras ({s} s)",
        "dict_load_failed": "Error al cargar: {msg}",
        "confirm_close_save": "Hay cambios sin guardar. ¿Guardar ahora?",
        "close_save": "Guardar",
        "close_no_save": "No guardar",
        "cancel": "Cancelar",
        "group_input": "Entrada y confirmación",
        "group_compat": "Compatibilidad y paginación",
        "group_priv": "Entrada sensible",
        "yes": "Sí",
        "no": "No",
        "skin_win11": "Windows 11",
        "skin_win10_new": "Win10 nueva",
        "skin_win10_old": "Win10 compatible",
        "skin_custom": "Skin personalizado",
        "dlg_choose_dict": "Elegir diccionario",
        "dlg_import": "Importar configuración",
        "dlg_export": "Exportar configuración",
        "dlg_ok": "Hecho",
        "dlg_err": "Error",
        "msg_import_ok": "¡Configuración importada!",
        "msg_export_ok": "¡Configuración exportada!",
        "msg_import_fail": "Error al importar: {e}",
        "msg_export_fail": "Error al exportar: {e}",
        "hotkey_click": "Clic para grabar",
        "hotkey_press": "Pulsa el atajo…",
        "power_tip": "Detener/Iniciar",
        "delete_tip": "Eliminar",
        "filter_txt": "Archivos de texto (*.txt);;Todos los archivos (*)",
        "filter_profile": "Archivos de configuración (*.json);;Todos los archivos (*)",
        "msg_import_invalid": "El archivo seleccionado no es una configuración válida.",
        "dict_err_missing": "Archivo de diccionario no encontrado: {path}",
        "dict_err_read": "Error al leer el diccionario: {msg}",
        "already_running": "EnglishAutoComplete ya se está ejecutando.",
        "dict_missing_title": "Falta el diccionario",
        "dict_missing_msg": "No se encontró el diccionario; la autocompletación no está disponible.\n\n{err}\n\nColoca 20k.txt (o data/20k.txt) en la carpeta del programa o elige uno en los ajustes.",
}}

VALID_LANGS = ("zh", "en", "ja", "ko", "fr", "de", "es")

# ================== 配置管理 ==================
def get_base_dir():
    if getattr(sys, 'frozen', False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))

BASE_DIR = get_base_dir()
DATA_DIR = os.path.join(BASE_DIR, "data")
CASE_WORDS_FILE = os.path.join(DATA_DIR, "case_words.txt")   # 强制大小写词表（每行一个词，只提供标准写法）
CONFIG_FILE = os.path.join(DATA_DIR, "config.json")
LEARN_FILE = os.path.join(DATA_DIR, "learn.json")
TYPO_FILE = os.path.join(DATA_DIR, "typo.json")
CUSTOM_SKIN_FILE = os.path.join(DATA_DIR, "custom_skin.json")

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
    "custom_words": [],
    "max_results": 5, "block_short_words": True, "show_length": 2,
    "font_size": 14, "box_size": 50, "ui_style": "win11", "lang": "zh",
    "trigger_delay": 0, "add_space": True, "enter_space": True, "force_case": True,
    "enable_learn": True, "fuzzy_match": True, "undo_cap": False, "autostart": False,
    "disable_password": True, "skip_ime": True, "smart_case": True, "pause_hotkey": "",
    "use_custom_skin": False,
    "page_key_bracket": True, "page_key_minus": True,
    "enable_typo_record": False, "typo_threshold": 3
}

DEFAULT_SKIN = {
    # 自定义皮肤 / “还原默认皮肤” / “还原默认设置” 统一用 Win10 新版配色；
    # 程序初始的候选框皮肤仍然是 Win11（见 DEFAULT_CONFIG 里的 ui_style）。
    "bg": "#E0DED7",
    "hl_bg": "#A6D8FF",
    "hl_text": "#000000",
    "text": "#000000",
    "hl_scale": 100,      # 高亮块占格子的百分比：100 = 刚好到边框内，不会超出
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

VALID_UI_STYLES = ("win11", "win10_old", "win10_new", "custom")

def _as_bool(value, default):
    if isinstance(value, bool): return value
    if isinstance(value, (int, float)): return bool(value)
    if isinstance(value, str): return value.strip().lower() in ("1", "true", "yes", "on")
    return default

def _as_int(value, default, lo, hi):
    try: number = int(value)
    except (TypeError, ValueError): return default
    return max(lo, min(hi, number))

def _clean_custom_words(raw):
    if not isinstance(raw, list): return []
    seen = set()
    result = []
    for w in raw:
        if not isinstance(w, str): continue
        w = w.strip().lower()
        if not WORD_RE.match(w): continue
        if w in seen: continue
        seen.add(w)
        result.append(w)
    return result

def normalize_config(raw):
    cfg = DEFAULT_CONFIG.copy()
    if not isinstance(raw, dict): return cfg
    if isinstance(raw.get("dict_path"), str) and raw["dict_path"].strip():
        cfg["dict_path"] = raw["dict_path"]
    cfg["custom_words"] = _clean_custom_words(raw.get("custom_words", []))
    if raw.get("lang") in VALID_LANGS: cfg["lang"] = raw["lang"]
    if raw.get("ui_style") in VALID_UI_STYLES: cfg["ui_style"] = raw["ui_style"]
    if isinstance(raw.get("pause_hotkey"), str): cfg["pause_hotkey"] = raw["pause_hotkey"]
    cfg["max_results"] = _as_int(raw.get("max_results", cfg["max_results"]), cfg["max_results"], 1, 9)
    cfg["show_length"] = _as_int(raw.get("show_length", cfg["show_length"]), cfg["show_length"], 1, 5)
    cfg["font_size"] = _as_int(raw.get("font_size", cfg["font_size"]), cfg["font_size"], 8, 24)
    cfg["box_size"] = _as_int(raw.get("box_size", cfg["box_size"]), cfg["box_size"], 0, 300)
    cfg["trigger_delay"] = _as_int(raw.get("trigger_delay", cfg["trigger_delay"]), cfg["trigger_delay"], 0, 500)
    cfg["typo_threshold"] = _as_int(raw.get("typo_threshold", cfg["typo_threshold"]), cfg["typo_threshold"], 1, 10)
    for key in ("block_short_words", "add_space", "enter_space", "enable_learn", "fuzzy_match",
                "undo_cap", "autostart", "disable_password", "skip_ime", "use_custom_skin", "smart_case",
                "page_key_bracket", "page_key_minus", "enable_typo_record", "force_case"):
        cfg[key] = _as_bool(raw.get(key, cfg[key]), cfg[key])
    cfg["smart_case"] = True        # 智能大写不给开关，永远开启
    return cfg

def load_custom_skin():
    raw = load_json(CUSTOM_SKIN_FILE, {})
    skin = DEFAULT_SKIN.copy()
    if isinstance(raw, dict):
        for k in DEFAULT_SKIN:
            if k in raw:
                skin[k] = raw[k]
    return skin

def save_custom_skin(skin):
    save_json(CUSTOM_SKIN_FILE, {k: skin[k] for k in DEFAULT_SKIN if k in skin})

def find_local_dict(original_path=None):
    candidates = []
    if original_path:
        basename = os.path.basename(original_path)
        candidates.extend([os.path.join(BASE_DIR, "data", basename), os.path.join(BASE_DIR, basename)])
    candidates.extend([os.path.join(BASE_DIR, "data", "20k.txt"),
                       os.path.join(BASE_DIR, "20k.txt"),
                       os.path.join(DATA_DIR, "20k.txt")])
    for c in candidates:
        if os.path.exists(c): return c
    return None

def set_autostart(enable):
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
                if not os.path.exists(pyw): pyw = os.path.abspath(sys.executable)
                main_py = os.path.join(BASE_DIR, "main.py")
                cmd = f'"{pyw}" "{main_py}"'
            existing = None
            try:
                k = winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_READ)
                try: existing, _ = winreg.QueryValueEx(k, app_name)
                except FileNotFoundError: existing = None
                finally: winreg.CloseKey(k)
            except FileNotFoundError: existing = None
            if existing == cmd: return True
            key = winreg.CreateKey(winreg.HKEY_CURRENT_USER, key_path)
            try: winreg.SetValueEx(key, app_name, 0, winreg.REG_SZ, cmd)
            finally: winreg.CloseKey(key)
        else:
            try:
                key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_SET_VALUE)
                try: winreg.DeleteValue(key, app_name)
                except FileNotFoundError: pass
                finally: winreg.CloseKey(key)
            except FileNotFoundError: pass
        return True
    except Exception as e:
        print(f"[警告] 设置开机自启动失败: {e}")
        return False

# ================== 后台写盘线程 ==================
class JsonSaver(QThread):
    """后台写 JSON：学习频率、拼写记录、配置都交给它写。

    写文件（还带 fsync）可能要几十毫秒，放在这个线程里，键盘回调和界面都不会被卡住。
    """

    def __init__(self):
        super().__init__()
        self.job_queue = queue.Queue()
        self.is_running = True

    def submit(self, file, data):
        if not self.is_running:
            return
        self.job_queue.put((file, data))

    def run(self):
        while self.is_running:
            try:
                file, data = self.job_queue.get(timeout=0.2)
            except queue.Empty:
                continue
            try:
                save_json(file, data)
            except Exception as e:
                print(f"[警告] 写入 {file} 失败: {e}")

    def stop(self):
        # 退出前把队列里剩下的任务全部写完，再结束线程
        self.is_running = False
        while True:
            try:
                file, data = self.job_queue.get_nowait()
            except queue.Empty:
                break
            try:
                save_json(file, data)
            except Exception:
                pass
        self.wait(1000)

# ================== 后台查词线程 ==================
class SearchWorker(QThread):
    """后台查词线程。

    模糊匹配要遍历词库，放在主线程会拖慢打字。这里只处理“最新的一次请求”，
    旧的请求直接丢掉，所以打字再快也不会越排越慢。
    """

    results_ready = Signal(int, str, object)    # 请求序号, 前缀, 结果列表

    def __init__(self, engine):
        super().__init__()
        self.engine = engine
        self.req_queue = queue.Queue()
        self.is_running = True
        self._seq = 0

    def request(self, prefix):
        # 丢掉还没处理的旧请求，只保留这一次
        while True:
            try:
                self.req_queue.get_nowait()
            except queue.Empty:
                break
        self._seq += 1
        self.req_queue.put((self._seq, prefix))
        return self._seq

    def run(self):
        while self.is_running:
            try:
                seq, prefix = self.req_queue.get(timeout=0.2)
            except queue.Empty:
                continue
            try:
                results = self.engine.search(prefix)
            except Exception as e:
                print(f"[警告] 查词失败: {e}")
                results = []
            if self.is_running:
                self.results_ready.emit(seq, prefix, results)

    def stop(self):
        self.is_running = False
        self.wait(1000)

# ================== 词库核心引擎 ==================
class WordEngine:
    LEARN_TAU = 30 * 24 * 3600
    LEARN_FACTOR = 1000
    CUSTOM_WORD_FREQ = 500000

    def __init__(self):
        if not os.path.exists(DATA_DIR): os.makedirs(DATA_DIR)
        self.config = normalize_config(load_json(CONFIG_FILE, {}))
        if self.config.get("dict_path"):
            self.config["dict_path"] = make_portable_path(self.config["dict_path"])
        self.custom_skin = load_custom_skin()
        self.learn_data = self._normalize_learn(load_json(LEARN_FILE, {}))
        self.typo_data = self._normalize_typo(load_json(TYPO_FILE, {}))
        self.words = []
        self.case_map = {}              # 小写 -> 词表里的标准写法（如 english -> English）
        self._snapshot = None           # (词表, 首字母索引, 长度索引)，加载完成后整体替换
        self._learn_dirty = False
        self._typo_dirty = False
        self._typo_version = 0          # 拼写纠正记录的版本号，界面靠它判断要不要刷新列表
        self.dict_error = None
        self._dict_lock = threading.Lock()
        self._learn_lock = threading.Lock()
        self._typo_lock = threading.Lock()
        self._dict_gen = 0
        self.dict_loaded = threading.Event()
        # 所有 JSON 写盘都丢给这个后台线程，界面线程不用等磁盘
        self.saver = JsonSaver()
        self.saver.start()
        self.reload_dictionary()

    def _normalize_learn(self, raw):
        normalized = {}
        if not isinstance(raw, dict): return normalized
        for k, v in raw.items():
            if isinstance(v, dict):
                try: count = int(v.get("count", 0))
                except (TypeError, ValueError): count = 0
                try: last = float(v.get("last", 0))
                except (TypeError, ValueError): last = 0.0
                normalized[k] = {"count": count, "last": last}
            else:
                try: count = int(v)
                except (TypeError, ValueError): count = 0
                normalized[k] = {"count": count, "last": 0.0}
        return normalized

    def _normalize_typo(self, raw):
        normalized = {}
        if not isinstance(raw, dict): return normalized
        for k, v in raw.items():
            if isinstance(v, dict):
                try: count = int(v.get("count", 0))
                except (TypeError, ValueError): count = 0
                correct = str(v.get("correct", ""))
                try: last = float(v.get("last", 0))
                except (TypeError, ValueError): last = 0.0
                if correct:
                    normalized[k] = {"count": count, "correct": correct, "last": last}
        return normalized

    def _learn_score(self, word, learn_data=None):
        data = self.learn_data if learn_data is None else learn_data
        entry = data.get(word)
        if not entry: return 0
        if isinstance(entry, dict):
            count = entry.get("count", 0)
            last = entry.get("last", 0.0)
        else:
            try: count = int(entry)
            except (TypeError, ValueError): count = 0
            last = 0.0
        if count <= 0: return 0
        if last and last > 0:
            dt = max(0.0, time.time() - last)
            decay = math.exp(-dt / self.LEARN_TAU)
        else:
            decay = 0.1
        return math.log(1 + count) * self.LEARN_FACTOR * decay

    def reload_dictionary(self):
        with self._dict_lock:
            self._dict_gen += 1
            gen = self._dict_gen
        self.dict_loaded.clear()
        threading.Thread(target=self._load_dict_task, args=(gen,), daemon=True).start()

    def _load_dict_task(self, gen=None):
        t = LANG_DICT.get(self.config.get("lang", "zh"), LANG_DICT["zh"])
        dict_error = None
        path = resolve_path(self.config["dict_path"])
        if not os.path.exists(path):
            local = find_local_dict(path)
            if local:
                self.config["dict_path"] = make_portable_path(local)
                try: self.save_config()
                except Exception: pass
                path = local

        temp_words = []
        dict_freq = {}              # 主词库里每个词的频率，词表里的词按它排序
        seen = set()                # 边读边去重，避免再生成一份同样大的列表（省内存）
        if not os.path.exists(path):
            dict_error = t["dict_err_missing"].format(path=path)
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
                        if word in seen: continue
                        seen.add(word)
                        freq = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else max(100000 - index, 1)
                        temp_words.append((word, freq))
                        dict_freq[word] = freq
            except Exception as e:
                dict_error = t["dict_err_read"].format(msg=e)

        # 词表只提供“标准写法”；词频不另设，跟主词库走：
        # 主词库里有的词，排名保持原样；没有的词用主词库的中位频率，不会因为“加进来”而冲到前面。
        median_freq = 0
        if temp_words:
            freqs = sorted(f for _, f in temp_words)
            median_freq = freqs[len(freqs) // 2]
        case_map = {}
        try:
            if os.path.exists(CASE_WORDS_FILE):
                with open(CASE_WORDS_FILE, 'r', encoding='utf-8') as f:
                    for line in f:
                        parts = line.strip().split()
                        if not parts or not WORD_RE.match(parts[0]):
                            continue
                        raw = parts[0]
                        key_l = raw.lower()
                        if key_l in case_map:
                            continue
                        case_map[key_l] = raw
                        if key_l in seen:
                            continue
                        seen.add(key_l)
                        temp_words.append((key_l, dict_freq.get(key_l, median_freq or 1000)))
        except Exception as e:
            print(f"[警告] 大小写词表读取失败: {e}")

        for w in self.config.get("custom_words", []):
            if not isinstance(w, str): continue
            w = w.strip().lower()
            if not WORD_RE.match(w): continue
            if w in seen: continue
            seen.add(w)
            temp_words.append((w, self.CUSTOM_WORD_FREQ))

        # 建两份索引（只存引用，不复制元组）：首字母索引用于前缀匹配，
        # 长度索引用于模糊匹配，查词时就不用每次扫两万条了。
        by_first = {}
        by_len = {}
        for item in temp_words:
            by_first.setdefault(item[0][0], []).append(item)
            by_len.setdefault(len(item[0]), []).append(item)

        with self._dict_lock:
            if gen is not None and gen != self._dict_gen: return
            self.words = temp_words
            self.case_map = case_map
            self._snapshot = (temp_words, by_first, by_len) if temp_words else None
            self.dict_error = dict_error
            self.dict_loaded.set()

    def save_config(self):
        """保存配置（交给后台线程写盘）。"""
        self.saver.submit(CONFIG_FILE, copy.deepcopy(self.config))

    def update_config(self, patch=None):
        """统一改配置的入口：合并修改后立即保存。"""
        if patch:
            self.config.update(patch)
        self.config["smart_case"] = True     # 智能大写强制开启，任何入口都改不掉
        self.save_config()

    def shutdown(self):
        """退出前把还没写完的数据全部落盘。"""
        try: self.flush_learn()
        except Exception: pass
        try: self.flush_typo()
        except Exception: pass
        self.saver.stop()

    def save_learn(self):
        with self._learn_lock:
            snapshot = copy.deepcopy(self.learn_data)
        self.saver.submit(LEARN_FILE, snapshot)

    def record_selection(self, word):
        if not word or not self.config["enable_learn"]: return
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

    @property
    def typo_version(self):
        """拼写纠正记录的版本号：每次增/删都会 +1，界面据此决定要不要重建列表。"""
        return self._typo_version

    def save_typo(self):
        with self._typo_lock:
            snapshot = copy.deepcopy(self.typo_data)
        self.saver.submit(TYPO_FILE, snapshot)
        self._typo_dirty = False

    def flush_typo(self):
        """有改动才写盘，由定时器每 3 秒调用一次（不要放到按键回调里）。"""
        if getattr(self, "_typo_dirty", False):
            try:
                self.save_typo()
                self._typo_dirty = False
            except Exception as e:
                print(f"[警告] 保存拼写纠正记录失败: {e}")

    def remove_typos_for(self, correct_word):
        """删除所有“正确词 = correct_word”的记录（界面上一条记录就是一个正确词）。"""
        removed = False
        with self._typo_lock:
            keys = [k for k, v in self.typo_data.items()
                    if isinstance(v, dict) and v.get("correct") == correct_word]
            for k in keys:
                del self.typo_data[k]
            if keys:
                removed = True
                self._typo_version += 1
                self._typo_dirty = True
        if removed:
            self.flush_typo()
        return removed

    def clear_typos(self):
        """清空全部拼写纠正记录。"""
        with self._typo_lock:
            if not self.typo_data:
                return
            self.typo_data = {}
            self._typo_version += 1
            self._typo_dirty = True
        self.flush_typo()

    def record_typo(self, wrong_word, correct_word):
        """记录“拼错的写法 → 正确词”。

        注意：_typo_lock 是普通锁，不能重入。以前在 with self._typo_lock 里面
        又调了 save_typo()（它也要拿同一把锁），第二次加锁会永远等下去，
        主线程就卡死成“未响应”。现在只在锁里改数据，写盘放到锁外面。
        """
        if not self.config.get("enable_typo_record", False): return
        if not wrong_word or not correct_word: return
        if wrong_word == correct_word: return
        if correct_word.startswith(wrong_word): return

        now = time.time()
        with self._typo_lock:
            entry = self.typo_data.get(wrong_word)
            if isinstance(entry, dict):
                entry["count"] = entry.get("count", 0) + 1
                entry["correct"] = correct_word
                entry["last"] = now
            else:
                self.typo_data[wrong_word] = {"count": 1, "correct": correct_word, "last": now}
            self._typo_dirty = True
            self._typo_version += 1

    def search(self, prefix):
        if not prefix: return []
        if not self.dict_loaded.is_set():
            self.dict_loaded.wait(timeout=0.5)
        # 直接拿词库快照（词表 + 首字母索引 + 长度索引），不复制整份词库。
        # 快照只在后台加载完成后整体替换，所以这里不加锁也安全。
        snap = self._snapshot
        if not snap: return []
        words, by_first, by_len = snap
        matched = []
        prefix_lower = prefix.lower()
        enable_learn = self.config["enable_learn"]
        max_results = self.config["max_results"]

        # 优先查错词记录：同一个词拼错够多次，就直接把正确词排在最前面
        with self._typo_lock:
            typo_entry = self.typo_data.get(prefix_lower)
        if typo_entry and typo_entry.get("count", 0) >= self.config.get("typo_threshold", 3):
            correct_word = typo_entry.get("correct")
            if correct_word:
                matched.append((float('inf'), len(correct_word), correct_word))

        # 前缀匹配只可能在“首字母相同”的分桶里，不用扫全表
        for word, freq in by_first.get(prefix_lower[0], ()):
            if word.startswith(prefix_lower):
                score = freq + 1000000
                if enable_learn: score += self._learn_score(word, self.learn_data)
                matched.append((score, len(word), word))

        fuzzy_trigger_threshold = max_results * 2
        if self.config.get("fuzzy_match") and len(prefix_lower) >= 2 and len(matched) < fuzzy_trigger_threshold:
            max_dist = 2 if len(prefix_lower) <= 5 else 3
            plen = len(prefix_lower)
            first_char = prefix_lower[0]
            # 模糊匹配只需要长度在 [plen-max_dist, plen+max_dist] 的词，按长度分桶取
            for wlen in range(plen - max_dist, plen + max_dist + 1):
                if wlen < 1: continue
                for word, freq in by_len.get(wlen, ()):
                    if word.startswith(prefix_lower):
                        continue
                    dist = bounded_damerau_levenshtein(prefix_lower, word, max_dist)
                    if dist <= max_dist:
                        ratio = 1.0 - dist / max(plen, wlen)
                        if word[0] != first_char:
                            ratio *= 0.5
                        score = freq * ratio
                        if enable_learn: score += self._learn_score(word, self.learn_data)
                        matched.append((score, wlen, word))

        seen = set(); unique_matched = []
        matched.sort(key=lambda x: (-x[0], x[1]))
        for item in matched:
            if item[2] not in seen:
                seen.add(item[2])
                unique_matched.append(item)
                if len(unique_matched) >= 50: break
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
    """全局键盘监听：把零散的按键整理成“用户正在输入的单词”，再通知主线程查词。

    这里只做轻量判断，查词、写盘都在别的线程。

    上屏时要模拟按退格，这些按键也会被全局钩子收到。做法是维护一条“待匹配按键
    队列”：只有和队首对得上的按键才算自己发的。按数量估算会在“文字不入钩子”的
    系统上多算，导致选词后一段时间里的真实按键被漏记，所以这里改成按名字逐个比对。
    """
    key_pressed = Signal(str, str, str, str)

    def __init__(self, engine):
        super().__init__()
        self.engine = engine
        self.current_word = ""          # 用户当前输入的单词（不含上屏补全的部分）
        self.is_running = True
        self.paused = False
        self.hook_id = None
        self.current_results = []       # 当前候选词列表
        self.visible = False            # 候选框是否正在显示
        self.current_page = 0
        self.highlight_index = 0
        self.last_hwnd = 0              # 上次按键时的前台窗口，切窗口就清空输入
        self.last_commit = None         # 上一次上屏的信息（退格撤销要用）

        self.search_prefix = ""         # 这批候选是哪个前缀查出来的
        self._echo_tokens = deque()     # 自己发出去的按键，等着被钩子按顺序认领
        self.echo_deadline = 0.0        # 认领截止时间，超时全部作废，避免吞键
        self._undo_flags = []           # 撤销时用来还原大小写状态
        self.suppress_candidates = False
        self.suppress_ok = False        # 钩子是否真的能拦截按键（不能拦截就不做智能撤销）
        self.case_state = "lower"
        self._input_upper_flags = []    # 每个字母输入时是否按着 Shift/CapsLock

    def run(self):
        try:
            self.hook_id = keyboard.hook(self.on_key_event, suppress=True)
            self.suppress_ok = True
        except Exception as e:
            print(f"[警告] suppress=True 挂载失败，回退为不拦截模式: {e}")
            try:
                self.hook_id = keyboard.hook(self.on_key_event, suppress=False)
            except Exception as e2:
                # 钩子彻底不可用（例如非 Windows 系统）：线程安静退出，别让异常拖垮程序
                print(f"[警告] 键盘钩子不可用: {e2}")
                return
            self.suppress_ok = False

    def stop(self):
        self.is_running = False
        if self.hook_id: keyboard.unhook(self.hook_id)

    def _is_upper_input(self):
        try:
            is_caps = bool(ctypes.windll.user32.GetKeyState(0x14) & 0x0001)
        except Exception:
            is_caps = False
        try:
            is_shift = keyboard.is_pressed('shift')
        except Exception:
            is_shift = False
        return is_caps ^ is_shift

    def expect_echo(self, tokens):
        """登记接下来自己会发出的按键（只登记真按键，Unicode 写入的文字钩子看不到）。"""
        self._echo_tokens = deque(tokens)
        self.echo_deadline = time.time() + 0.35 if tokens else 0.0

    def drop_echo(self):
        """放弃还没被认领的按键登记。"""
        self._echo_tokens.clear()
        self.echo_deadline = 0.0

    def _match_echo(self, name):
        """认领一个按键。返回 echo（自己发的）/ foreign（这期间用户按了别的）/ None（平常）。"""
        if not self._echo_tokens:
            return None
        if time.time() > self.echo_deadline:
            self.drop_echo()
            return None

        def same(a, b):
            return a == b or (len(a) == 1 and len(b) == 1 and a.lower() == b.lower())

        # Shift 只是大写字母的陪衬，发不发因系统而异，直接放行
        if name in ("shift", "left shift", "right shift"):
            return "echo"

        expected = self._echo_tokens[0]
        if expected == "shift" and len(self._echo_tokens) > 1 and same(self._echo_tokens[1], name):
            self._echo_tokens.popleft()
            expected = self._echo_tokens[0]
        if same(name, expected):
            self._echo_tokens.popleft()
            if not self._echo_tokens:
                self.echo_deadline = 0.0
            return "echo"
        return "foreign"

    def _compute_case_state(self):
        if not self._input_upper_flags:
            return "lower"
        if len(self._input_upper_flags) == 1:
            return "upper" if self._input_upper_flags[0] else "lower"
        if all(self._input_upper_flags):
            return "upper"
        if self._input_upper_flags[0] and not any(self._input_upper_flags[1:]):
            return "title"
        return "lower"

    def _reset_case(self):
        self._input_upper_flags = []
        self.case_state = "lower"

    def _move_highlight(self, step):
        """把候选高亮移动 step 个位置（-1 上，+1 下）。

        位置按“全列表”计算，所以从第 1 页最后一项再按 ↓ 会自动翻到第 2 页；
        到两头就停住，不会绕回去（和微软输入法一致）。
        """
        max_res = max(1, self.engine.config["max_results"])
        total = len(self.current_results)
        if total <= 0:
            return
        pos = self.current_page * max_res + self.highlight_index + step
        if pos < 0: pos = 0
        elif pos >= total: pos = total - 1
        page, hidx = divmod(pos, max_res)
        self.current_page = page
        self.highlight_index = hidx
        self.key_pressed.emit("move", "", "", f"{page},{hidx}")

    def on_key_event(self, event):
        if not self.is_running or self.paused: return True
        if event.event_type != keyboard.KEY_DOWN: return True

        # 自己发的按键放行但不记账；这期间用户又按了别的键就先挡下，免得打乱状态。
        echo = self._match_echo(event.name)
        if echo == "echo":
            return True
        if echo == "foreign":
            return False

        key = event.name
        if key in IGNORE_KEYS: return True
        if keyboard.is_pressed('ctrl') or keyboard.is_pressed('alt') or keyboard.is_pressed('windows'):
            return True

        curr_hwnd = get_foreground_hwnd()
        if curr_hwnd != self.last_hwnd:
            self.current_word = ""
            self.visible = False
            self.search_prefix = ""
            self.last_hwnd = curr_hwnd
            self.last_commit = None
            self.suppress_candidates = False
            self._reset_case()
            self.key_pressed.emit("reset", "", "", "")

        config = self.engine.config

        # ===== 智能撤销（退格撤回上一次上屏） =====
        # 规则很简单：
        #   1) 只在上屏后 3 秒内、且这次上屏记录还没用过时生效；
        #   2) 一旦用掉就立刻清掉记录，所以“连按两次退格”绝不会撤销两次；
        #   3) 触发后马上锁键，主线程重播完再解锁，用户手快按下的退格不会叠加。
        # 智能撤销：刚上屏、还没接着打别的字时，按退格退回原来的前缀。
        # 这个退格会被拦下，所以不会出现“系统删一个字、我们又删一遍”的多删。
        if (key == 'backspace' and config.get("undo_cap", False) and self.last_commit
                and not self.current_word and not self.visible):
            info = self.last_commit
            self.last_commit = None
            if self.suppress_ok and time.time() - info["timestamp"] < 3.0:
                self.visible = False
                self.current_results = []
                self.search_prefix = ""
                self.suppress_candidates = False
                # 撤销完成后，输入框里的内容会变回原来的前缀
                self.current_word = info["prefix"]
                self._undo_flags = list(info.get("upper_flags") or [])
                flags = self._undo_flags[:len(info["prefix"])]
                self._input_upper_flags = flags + [False] * (len(info["prefix"]) - len(flags))
                self.case_state = self._compute_case_state()
                self.key_pressed.emit("undo", info["word"], info["append"], info["prefix"])
                return False

        if key != 'backspace':
            self.last_commit = None

        if self.visible and key in ['-', '=', '[', ']']:
            allow_bracket = config.get("page_key_bracket", True)
            allow_minus = config.get("page_key_minus", True)
            if (key in ['[', ']'] and allow_bracket) or (key in ['-', '='] and allow_minus):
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

        if key == 'esc' and self.current_word:
            delete_count = len(self.current_word)
            self.current_word = ""
            self.visible = False
            self.current_results = []
            self.search_prefix = ""
            self.suppress_candidates = False
            self._reset_case()
            self.key_pressed.emit("clear_word", str(delete_count), "", "")
            return False

        if self.visible:
            if key.isdigit() and key != '0':
                if self.search_prefix != self.current_word:
                    self.current_word = ""
                    self.visible = False
                    self.current_results = []
                    self.search_prefix = ""
                    self.suppress_candidates = False
                    self._reset_case()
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
                self._reset_case()
                self.key_pressed.emit("reset", "", "", "")
                return True
            elif key == 'tab':
                base = self.current_page * config["max_results"]
                self.trigger_select(base + self.highlight_index, append_char='')
                return False
            elif key in ('up', 'down'):
                # ↑↓ 在候选里移动高亮（仿微软输入法），跨过一页就自动翻页
                self._move_highlight(-1 if key == 'up' else 1)
                return False
            elif key == 'enter':
                # Enter 只收起候选框；勾了“Enter 上屏后自动加空格”才补一个空格
                self.visible = False
                self.current_results = []
                self.search_prefix = ""
                self.suppress_candidates = True
                self.key_pressed.emit("reset", key, "__ENTER__", "")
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
                self._reset_case()
                self.key_pressed.emit("reset", key, "", "")
                return True

        if key == 'backspace':
            if not is_input_context():
                self.current_word = ""
                self.visible = False
                self.search_prefix = ""
                self.suppress_candidates = False
                self._reset_case()
                self.key_pressed.emit("reset", key, "", "")
                return True
            self.current_word = self.current_word[:-1]
            if self._input_upper_flags:
                self._input_upper_flags.pop()
            self.case_state = self._compute_case_state()
            self.suppress_candidates = False
            if self.visible:
                self.visible = False
                self.current_results = []
                self.search_prefix = ""
                self.key_pressed.emit("reset", key, "", "")
            self.key_pressed.emit("update", key, self.current_word, "")
            return True

        if len(key) > 1:
            self.current_word = ""
            self.visible = False
            self.current_results = []
            self.search_prefix = ""
            self.suppress_candidates = False
            self._reset_case()
            self.key_pressed.emit("reset", key, "", "")
            return True

        if key.isalpha():
            if not is_editable_focus():
                self.current_word = ""
                self.visible = False
                self.search_prefix = ""
                self.suppress_candidates = False
                self._reset_case()
                self.key_pressed.emit("reset", key, "", "")
                return True
            if config.get("skip_ime", True) and is_ime_active():
                if self.current_word:
                    self.current_word = ""
                    self.visible = False
                    self.search_prefix = ""
                    self.suppress_candidates = False
                    self._reset_case()
                    self.key_pressed.emit("reset", "", "", "")
                return True

            upper = self._is_upper_input()
            self._input_upper_flags.append(upper)
            self.current_word += key
            self.case_state = self._compute_case_state()

            if self.suppress_candidates:
                return True
            if self.visible:
                self.key_pressed.emit("update", key, self.current_word, "__IMMEDIATE__")
            else:
                self.key_pressed.emit("update", key, self.current_word, "")
            return True

        if self.current_word or self.visible:
            self.current_word = ""
            self.current_results = []
            self.visible = False
            self.search_prefix = ""
            self.suppress_candidates = False
            self._reset_case()
            self.key_pressed.emit("reset", key, "", "")
        else:
            self.suppress_candidates = False
        return True

    def trigger_select(self, index, append_char=""):
        if index >= len(self.current_results): return
        selected_word = self.current_results[index]
        cfg = self.engine.config
        final_append = append_char
        if not final_append:
            final_append = ' ' if cfg["add_space"] else ''
        # 要补的空格在这里就定好，控制器直接用，不再二次判断
        extra_info = f"__KEY__{final_append}"
        self.last_commit = {
            "word": selected_word,
            "append": final_append,
            "prefix": self.current_word,
            "upper_flags": list(self._input_upper_flags),
            "timestamp": time.time()
        }
        self.key_pressed.emit("select", selected_word, self.current_word, extra_info)
        self.current_word = ""
        self.visible = False
        self.current_results = []
        self.search_prefix = ""
        self.suppress_candidates = False
        self._reset_case()
#============core.py==========
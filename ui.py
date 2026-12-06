#============ui.py==========
import os
import re
import time
import ctypes
from ctypes import wintypes
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout,
                               QLabel, QPushButton, QComboBox, QCheckBox,
                               QFileDialog, QSlider, QTabWidget, QSizePolicy,
                               QScrollArea, QMessageBox, QApplication,
                               QGroupBox, QGridLayout, QLineEdit,
                               QListWidget, QListWidgetItem, QDialog, QPlainTextEdit)
from PySide6.QtCore import Qt, Signal, QTimer, QRectF, QPointF, QSize
from PySide6.QtGui import (QFont, QCursor, QColor, QPixmap, QPainter, QPen, 
                           QBrush, QLinearGradient, QKeySequence)

from core import (LANG_DICT, DEFAULT_CONFIG, DEFAULT_SKIN, load_custom_skin, save_custom_skin,
                  resolve_path, make_portable_path, save_json, load_json, CONFIG_FILE,
                  DATA_DIR, CUSTOM_SKIN_FILE, CASE_WORDS_FILE, CaretWorker, BASE_DIR,
                  set_autostart, normalize_config, WORD_RE)

DEFAULT_STYLE = "win11"

# 界面语言：左边是存进配置的语言码，右边是下拉框里显示的名字（用各自语言写）
LANG_OPTIONS = [
    ("zh", "中文"), ("en", "English"), ("ja", "日本語"),
    ("ko", "한국어"), ("fr", "Français"), ("de", "Deutsch"), ("es", "Español"),
]

# “还原 / 清除”这一类按钮统一用这个颜色，和“还原默认设置”保持一致
DANGER_BTN_STYLE = (
    "QPushButton { color: #D83B01; border-color: #FFB900; } "
    "QPushButton:hover { background-color: #FFF4CE; } "
    "QPushButton:disabled { color: #B0B0B0; border-color: #E6E6E6; background-color: #F2F2F2; }"
)

STYLE_PRESETS = {
    # Windows 11：浅灰底、圆角、高亮不填满，键盘高亮左侧一条蓝色竖杠（鼠标高亮没有）
    "win11": {
        "base": "CandidateWindow { background-color: #F9F9F9; border: 1px solid #E5E5E5; border-radius: 6px; } QLabel { color: #000000; padding: 4px 10px; background: transparent; border: none; }",
        "margins": (6, 4, 6, 4), "spacing": 10,
        "hl_bg": "#F0F0F0", "hl_text": "#000000", "text": "#000000",
        "hover_bg": "#F0F0F0", "hover_text": "#000000",
        "radius": 4.0, "hl_radius": "4px", "inset": 3, "bar": True, "bar_ratio": 0.7,
        "bar_color": "#0078D7", "bar_w": 3.0,
    },
    # Win10 新版：暖灰底，键盘高亮浅蓝黑字，鼠标高亮灰黑字，全部填满、直角、上下左右不留空隙
    "win10_new": {
        "base": "CandidateWindow { background-color: #E0DED7; border: 1px solid #D6D3CB; border-radius: 0px; } QLabel { color: #000000; padding: 4px 8px; background: transparent; border: none; }",
        "margins": (0, 0, 0, 0), "spacing": 0,
        "hl_bg": "#A6D8FF", "hl_text": "#000000", "text": "#000000",
        "hover_bg": "#C9C6C2", "hover_text": "#000000",
        "radius": 0.0, "hl_radius": "0px", "inset": 0, "bar": False, "bar_ratio": 0.0,
        "bar_color": "#0078D7", "bar_w": 0.0,
    },
    # Win10 兼容版：纯白底、直角、填满、上下左右不留空隙；键盘高亮深蓝白字，鼠标高亮浅蓝黑字
    "win10_old": {
        "base": "CandidateWindow { background-color: #FFFFFF; border: 1px solid #CCCCCC; border-radius: 0px; } QLabel { color: #000000; padding: 4px 8px; background: transparent; border: none; }",
        "margins": (0, 0, 0, 0), "spacing": 0,
        "hl_bg": "#0078D7", "hl_text": "#FFFFFF", "text": "#000000",
        "hover_bg": "#A6D8FF", "hover_text": "#000000",
        "radius": 0.0, "hl_radius": "0px", "inset": 0, "bar": False, "bar_ratio": 0.0,
        "bar_color": "#0078D7", "bar_w": 0.0,
    },
}


def styled_for_box(preset, box_size):
    """按“边框大小”（0~100，50 为皮肤原样）算出上下/左右留白，返回改好的预设。"""
    try:
        box = int(box_size)
    except (TypeError, ValueError):
        box = 50
    box = max(0, min(300, box))
    # 0 -> 完全贴边（留白为 0），50 -> 皮肤原样，100 -> 1.8 倍，200 -> 3 倍，300 -> 4.2 倍
    if box <= 50:
        scale = box / 50.0
    elif box <= 100:
        scale = 1.0 + 0.8 * (box - 50) / 50.0
    elif box <= 200:
        scale = 1.8 + 1.2 * (box - 100) / 100.0
    else:
        scale = 3.0 + 1.2 * (box - 200) / 100.0

    p = dict(preset)
    m = re.search(r"padding:\s*(\d+)px\s+(\d+)px", p.get("base", ""))
    pad_y, pad_x = (int(m.group(1)), int(m.group(2))) if m else (4, 8)
    pad_y = max(0, int(round(pad_y * scale)))
    pad_x = max(0, int(round(pad_x * scale)))
    p["base"] = re.sub(r"padding:\s*\d+px\s+\d+px", f"padding: {pad_y}px {pad_x}px", p["base"])
    p["margins"] = tuple(max(0, int(round(v * scale))) for v in p["margins"])
    p["pad"] = (pad_y, pad_x)
    return p


def get_style(name, custom_skin=None):
    """预设皮肤完全独立；只有 name=='custom' 时才用 custom_skin，且无边框。"""
    if name == "custom":
        s = custom_skin if custom_skin is not None else DEFAULT_SKIN
        bg = s.get("bg", DEFAULT_SKIN["bg"])
        hl_bg = s.get("hl_bg", DEFAULT_SKIN["hl_bg"])
        hl_text = s.get("hl_text", DEFAULT_SKIN["hl_text"])
        text = s.get("text", DEFAULT_SKIN["text"])
        try:
            hl_scale = int(s.get("hl_scale", 100))
        except (TypeError, ValueError):
            hl_scale = 100
        hl_scale = max(0, min(100, hl_scale))
        return {
            "base": (f"CandidateWindow {{ background-color: {bg}; border: none; border-radius: 0px; }} "
                     f"QLabel {{ color: {text}; padding: 4px 8px; background: transparent; border: none; }}"),
            # 和 Win10 兼容版一样贴边：高亮 100% 时上下左右不留缝
            "margins": (0, 0, 0, 0), "spacing": 0,
            "hl_bg": hl_bg, "hl_text": hl_text, "hl_radius": "0px", "text": text,
            "hover_bg": hl_bg, "hover_text": hl_text,
            "radius": 0.0, "inset": 0, "bar": False, "bar_ratio": 0.0,
            "bar_color": "#0078D7", "bar_w": 0.0, "hl_scale": hl_scale,
        }
    return STYLE_PRESETS.get(name, STYLE_PRESETS[DEFAULT_STYLE])


class PowerButton(QPushButton):
    """红色电源键图标按钮：圆圈带缺口 + 顶部竖线"""
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(22, 22)
        self.setCursor(Qt.PointingHandCursor)
        self._hover = False
        self.setAttribute(Qt.WA_Hover, True)
        self.setFocusPolicy(Qt.NoFocus)
        # 这里必须把 padding / min-width 全部清零：全局样式表给 QPushButton 留了
        # 6px 内边距和 60px 最小宽度，不清掉的话按钮看着很大、图标被挤到中间，
        # 点起来也像“点偏了”（这就是之前碰撞箱不对的原因）。
        self.setStyleSheet(
            "QPushButton { border: none; background: transparent; padding: 0px; "
            "margin: 0px; min-width: 0px; min-height: 0px; }")

    def enterEvent(self, event):
        self._hover = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hover = False
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        cx, cy = w / 2.0, h / 2.0 + 2.0
        r = min(w, h) * 0.38
        color = QColor("#FF0000") if self._hover else QColor("#D83B01")
        painter.setPen(QPen(color, 2.2, Qt.SolidLine, Qt.RoundCap))
        painter.setBrush(Qt.NoBrush)
        rect = QRectF(cx - r, cy - r, r * 2, r * 2)
        painter.drawArc(rect, 120 * 16, 300 * 16)
        painter.drawLine(QPointF(cx, cy - r - 1.5), QPointF(cx, cy - r * 0.2))
        painter.end()


class CustomWordEdit(QLineEdit):
    """自定义词汇输入框：获得焦点时抑制全局自动补全框，避免误弹。"""
    def __init__(self, controller, parent=None):
        super().__init__(parent)
        self._controller = controller

    def focusInEvent(self, event):
        super().focusInEvent(event)
        if self._controller is not None:
            self._controller.ui_block_autocomplete = True

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        if self._controller is not None:
            self._controller.ui_block_autocomplete = False


class SVWidget(QWidget):
    sv_changed = Signal(int, int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.hue = 0
        self.sat = 255
        self.val = 255
        self.setMinimumSize(160, 120)
        self.setCursor(Qt.CrossCursor)

    def set_hsv(self, h, s, v):
        self.hue = h
        self.sat = s
        self.val = v
        self.update()

    def set_hue(self, h):
        self.hue = h
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        w = self.width()
        h = self.height()

        base_color = QColor.fromHsv(self.hue, 255, 255)
        painter.fillRect(0, 0, w, h, base_color)

        grad_white = QLinearGradient(0, 0, w, 0)
        grad_white.setColorAt(0, QColor(255, 255, 255, 255))
        grad_white.setColorAt(1, QColor(255, 255, 255, 0))
        painter.fillRect(0, 0, w, h, grad_white)

        grad_black = QLinearGradient(0, 0, 0, h)
        grad_black.setColorAt(0, QColor(0, 0, 0, 0))
        grad_black.setColorAt(1, QColor(0, 0, 0, 255))
        painter.fillRect(0, 0, w, h, grad_black)

        x = int(self.sat / 255.0 * w)
        y = int((1.0 - self.val / 255.0) * h)
        
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(QPen(Qt.white, 1.5))
        painter.setBrush(Qt.NoBrush)
        painter.drawEllipse(x - 5, y - 5, 10, 10)
        painter.setPen(QPen(Qt.black, 1))
        painter.drawEllipse(x - 6, y - 6, 12, 12)

    def mousePressEvent(self, event):
        self.update_color(event.position())

    def mouseMoveEvent(self, event):
        if event.buttons() & Qt.LeftButton:
            self.update_color(event.position())

    def update_color(self, pos):
        w = max(1, self.width())
        h = max(1, self.height())
        x = max(0, min(w, pos.x()))
        y = max(0, min(h, pos.y()))
        self.sat = int(x / w * 255)
        self.val = int((1.0 - y / h) * 255)
        self.update()
        self.sv_changed.emit(self.sat, self.val)


class HueWidget(QWidget):
    hue_changed = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.hue = 0
        self.setFixedHeight(20)
        self.setCursor(Qt.PointingHandCursor)

    def set_hue(self, h):
        self.hue = h
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        w = self.width()
        h = self.height()

        grad = QLinearGradient(0, 0, w, 0)
        for i in range(7):
            grad.setColorAt(i / 6.0, QColor.fromHsv(int(i * 255 / 6), 255, 255))
        painter.fillRect(0, 0, w, h, grad)

        x = int(self.hue / 255.0 * w)
        painter.setPen(QPen(Qt.white, 2))
        painter.drawLine(x, 0, x, h)
        painter.setPen(QPen(Qt.black, 1))
        painter.drawLine(x+1, 0, x+1, h)

    def mousePressEvent(self, event):
        self.update_hue(event.position())

    def mouseMoveEvent(self, event):
        if event.buttons() & Qt.LeftButton:
            self.update_hue(event.position())

    def update_hue(self, pos):
        w = max(1, self.width())
        x = max(0, min(w, pos.x()))
        self.hue = int(x / w * 255)
        self.update()
        self.hue_changed.emit(self.hue)


class ColorPickerPopup(QWidget):
    """纯净拾色器弹窗：无输入框、无确定按钮，实时应用"""
    color_changed = Signal(str)

    def __init__(self, parent, current="#FFFFFF"):
        super().__init__(parent, Qt.Popup | Qt.FramelessWindowHint)
        self.setFixedSize(176, 156)
        self.setStyleSheet("ColorPickerPopup { background-color: #F0F0F0; border: 1px solid #888; }")
        
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(8)

        self.sv = SVWidget()
        self.hue = HueWidget()
        
        layout.addWidget(self.sv)
        layout.addWidget(self.hue)

        self.sv.sv_changed.connect(self._on_sv_changed)
        self.hue.hue_changed.connect(self._on_hue_changed)

        self._current_color = current
        c = QColor(current)
        if c.isValid():
            h = c.hue() if c.hue() != -1 else 0
            self.sv.set_hsv(h, c.saturation(), c.value())
            self.hue.set_hue(h)

    def _on_sv_changed(self, sat, val):
        c = QColor.fromHsv(self.hue.hue, sat, val)
        self._current_color = c.name()
        self.color_changed.emit(self._current_color)

    def _on_hue_changed(self, hue):
        self.sv.set_hue(hue)
        c = QColor.fromHsv(hue, self.sv.sat, self.sv.val)
        self._current_color = c.name()
        self.color_changed.emit(self._current_color)


class ColorSwatchButton(QPushButton):
    """只显示颜色，不显示色值文本，点击弹出纯净拾色器"""
    color_changed = Signal(str)

    def __init__(self, color="#FFFFFF"):
        super().__init__()
        self._color = color
        self.setFixedSize(48, 24)
        self.setCursor(Qt.PointingHandCursor)
        self._apply()
        self.clicked.connect(self._pick)

    def set_color(self, color):
        self._color = color
        self._apply()

    def color(self):
        return self._color

    def _apply(self):
        self.setStyleSheet(
            f"QPushButton {{ background-color: {self._color}; border: 1px solid #888; border-radius: 3px; }}"
            f"QPushButton:hover {{ border: 1px solid #0078D4; }}"
        )
        self.setText("")

    def _pick(self):
        popup = ColorPickerPopup(self, self._color)
        popup.color_changed.connect(self._on_pick)
        
        anchor = self.mapToGlobal(self.rect().topRight())
        x = anchor.x() + 4
        y = anchor.y() - popup.height()
        
        screen = QApplication.screenAt(anchor)
        if screen:
            geo = screen.availableGeometry()
            if x + popup.width() > geo.right():
                x = self.mapToGlobal(self.rect().left()).x() - popup.width() - 4
            if y < geo.top():
                y = anchor.y() + 4
                
        popup.move(x, y)
        popup.show()

    def _on_pick(self, color):
        self.set_color(color)
        self.color_changed.emit(color)


class HotkeyEdit(QLineEdit):
    """现代化快捷键录制框：点击后提示，按下按键自动捕获（提示文字跟随界面语言）"""
    def __init__(self, text="", click_text="点击录制快捷键", press_text="请按下快捷键..."):
        super().__init__()
        self.click_text = click_text
        self.press_text = press_text
        self.setReadOnly(True)
        self.setText(text)
        self.setAlignment(Qt.AlignCenter)
        self.setPlaceholderText(click_text)
        self.setCursor(Qt.PointingHandCursor)
        self.setMinimumWidth(140)
        self.recording = False

    def set_lang_texts(self, click_text, press_text):
        """切换界面语言时同步更新占位提示和录制中的提示。"""
        self.click_text = click_text
        self.press_text = press_text
        self.setPlaceholderText(click_text)
        if self.recording:
            self.setText(press_text)

    def focusInEvent(self, event):
        super().focusInEvent(event)
        self.recording = True
        self.setText(self.press_text)
        self.setStyleSheet("border: 1px solid #0078D4; background-color: #E5F1FB; color: #0067C0; border-radius: 4px; padding: 4px; font-weight: bold;")

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        self.recording = False
        self.setStyleSheet("")
        if not self.text() or self.text() == self.press_text:
            self.setText("")

    def keyPressEvent(self, event):
        if not self.recording:
            return super().keyPressEvent(event)

        if event.key() == Qt.Key_Escape:
            self.setText("")
            self.clearFocus()
            return

        mods = []
        if event.modifiers() & Qt.ControlModifier: mods.append("ctrl")
        if event.modifiers() & Qt.ShiftModifier: mods.append("shift")
        if event.modifiers() & Qt.AltModifier: mods.append("alt")
        if event.modifiers() & Qt.MetaModifier: mods.append("windows")

        key = event.key()
        if key in (Qt.Key_Control, Qt.Key_Shift, Qt.Key_Alt, Qt.Key_Meta):
            return

        key_text = ""
        if Qt.Key_A <= key <= Qt.Key_Z:
            key_text = chr(key).lower()
        elif Qt.Key_0 <= key <= Qt.Key_9:
            key_text = chr(key)
        elif key == Qt.Key_Space:
            key_text = "space"
        elif Qt.Key_F1 <= key <= Qt.Key_F12:
            key_text = f"f{key - Qt.Key_F1 + 1}"
        else:
            return

        if not mods:
            # 只按了普通键（没有 Ctrl/Shift/Alt/Win）不算快捷键，直接忽略
            return

        hotkey = "+".join(mods + [key_text])
        self.setText(hotkey)
        self.clearFocus()


class PopupComboBox(QComboBox):
    """普通下拉框，只多一个信号：下拉列表被打开的那一刻发出。

    “点开下拉框”不是“选完某一项”，Qt 的 activated 信号只在你选中某项时才发，
    所以首次运行的提示红点必须绑在 showPopup 上（鼠标点开、键盘 Alt+↓ 都算）。
    """

    popup_opened = Signal()

    def showPopup(self):
        super().showPopup()
        self.popup_opened.emit()


class ClickableLabel(QLabel):
    clicked = Signal(int)
    entered = Signal(int)

    def __init__(self, index, parent=None):
        super().__init__(parent)
        self._index = index
        self.state = "normal"      # normal / key（键盘选中）/ hover（鼠标悬停）
        self.pal = {}              # 当前皮肤的画法参数
        self.setMouseTracking(True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setFocusPolicy(Qt.NoFocus)
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Preferred)

    def set_state(self, state, pal):
        """切换这一格的显示状态（键盘高亮 / 鼠标高亮 / 普通），画法参数由皮肤提供。"""
        self.state = state
        self.pal = pal or {}
        self.update()

    def paintEvent(self, event):
        """自己画背景和高亮：QSS 画不出“压在高亮左边缘上的竖杠”，只能用画笔。"""
        pal = self.pal or {}
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)

        if self.state != "normal" and pal:
            inset = pal.get("inset", 2)
            r = QRectF(self.rect()).adjusted(inset, inset, -inset, -inset)
            # 自定义皮肤可以调“高亮大小”：0%~100%，100% 刚好到边框内，永远不会超出
            scale = max(0.0, min(1.0, float(pal.get("hl_scale", 100)) / 100.0))
            if scale < 1.0:
                dw = r.width() * (1.0 - scale) / 2.0
                dh = r.height() * (1.0 - scale) / 2.0
                r = QRectF(r.left() + dw, r.top() + dh, r.width() - 2 * dw, r.height() - 2 * dh)
            radius = float(pal.get("radius", 4.0))
            radius = min(radius, r.width() / 2.0, r.height() / 2.0)
            fill = pal["hl_bg"] if self.state == "key" else pal.get("hover_bg", pal["hl_bg"])
            fg = pal["hl_text"] if self.state == "key" else pal.get("hover_text", pal["hl_text"])

            p.setPen(Qt.NoPen)
            p.setBrush(QColor(fill))
            if radius > 0:
                p.drawRoundedRect(r, radius, radius)
            else:
                p.drawRect(r)

            # 键盘高亮左边那条蓝杠：竖轴正好压在圆角高亮框的左边缘上
            if self.state == "key" and pal.get("bar") and pal.get("bar_ratio", 0) > 0:
                bw = float(pal.get("bar_w", 3.0))
                h = r.height() * float(pal["bar_ratio"])
                cy = r.center().y()
                p.setBrush(QColor(pal.get("bar_color", "#0078D7")))
                p.drawRoundedRect(QRectF(r.left() - bw / 2.0, cy - h / 2.0, bw, h), bw / 2.0, bw / 2.0)

            p.setPen(QColor(fg))
        else:
            p.setPen(QColor(pal.get("text", "#000000")))

        p.setFont(self.font())
        p.drawText(self.rect(), Qt.AlignCenter, self.text())

    def mousePressEvent(self, event):
        # 按下不选：等松开再选，这样整个点击都落在候选框里，不会漏到下面的编辑窗口
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.clicked.emit(self._index)
        super().mouseReleaseEvent(event)

    def enterEvent(self, event):
        self.entered.emit(self._index)
        super().enterEvent(event)

    def mouseMoveEvent(self, event):
        # 候选框隐藏后又在原来的位置弹出来时，Qt 可能不再发 enterEvent（它以为鼠标
        # 还在里面），表现为“第二次使用候选不高亮、但点下去照样能选”。
        # 鼠标一移动就补发一次，这个问题就没了。
        self.entered.emit(self._index)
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
        self._hover_index = -1         # 鼠标正停在哪个候选上（-1 = 没停在任何一个）
        self.current_page = 0          # 当前显示的是第几页（方向键翻页时要用）
        self._current_max_res = 5

        for i in range(9):
            label = ClickableLabel(i)
            label.clicked.connect(self.on_mouse_click)
            label.entered.connect(self.on_hover)
            self.layout.addWidget(label)
            label.hide()
            self.labels.append(label)

        self.apply_style()
        self.hide()

        self.caret_worker = CaretWorker()
        self.caret_worker.caret_ready.connect(self._on_caret_ready)
        self.caret_worker.start()

    def showEvent(self, event):
        super().showEvent(event)
        try:
            hwnd = int(self.winId())
            GWL_EXSTYLE = -20
            WS_EX_NOACTIVATE = 0x08000000
            ex_style = ctypes.windll.user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
            ctypes.windll.user32.SetWindowLongW(hwnd, GWL_EXSTYLE, ex_style | WS_EX_NOACTIVATE)
        except Exception:
            pass

    def on_mouse_click(self, index):
        """鼠标在候选上松开：记录选中项，然后马上上屏并收起候选框。"""
        if index >= len(self.display_list):
            return
        self.highlight_index = index
        self._hover_index = -1
        self.refresh_labels_style()
        self.word_selected.emit(self.display_list[index], "__MOUSE__")

    def on_hover(self, index):
        """鼠标移到某一项上：只改“视觉高亮”，不动键盘选中的那一项。

        鼠标高亮和键盘高亮是两回事：这里只记录“鼠标停在哪个格子上”，
        两格会同时亮（键盘选中的那格有自己的蓝色竖杠，很好区分）。
        """
        if not self.isVisible() or index >= len(self.display_list):
            return
        if self._hover_index == index:
            return
        self._hover_index = index
        self.refresh_labels_style()

    def leaveEvent(self, event):
        if self.isVisible() and self._hover_index >= 0:
            self._hover_index = -1
            self.refresh_labels_style()
        super().leaveEvent(event)

    def _get_preset(self):
        style_name = self.engine.config.get("ui_style", DEFAULT_STYLE)
        skin = self.engine.custom_skin if style_name == "custom" else None
        return get_style(style_name, skin)

    def apply_style(self):
        preset = styled_for_box(self._get_preset(), self.engine.config.get("box_size", 50))
        font_size = self.engine.config.get("font_size", 14)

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
        """给每一格定状态：键盘选中的、鼠标停着的、其他的。

        键盘高亮和鼠标高亮允许同时存在：方向键停在第 3 个、鼠标又悬在别的格子，
        两格会各自亮起来（和 Win11 原版一致）。
        """
        preset = self._get_preset()

        # 高亮下标越界（比如停在很后面的一页）时回到第一项，保证一定有高亮
        if self.highlight_index >= len(self.display_list):
            self.highlight_index = 0

        for i in range(len(self.display_list)):
            if i == self.highlight_index:
                self.labels[i].set_state("key", preset)
            elif i == self._hover_index:
                self.labels[i].set_state("hover", preset)
            else:
                self.labels[i].set_state("normal", preset)

    def update_candidates(self, results, page=0, max_res=5):
        if not results:
            self.hide(); return

        self.current_results = results
        self._current_max_res = max_res
        self.current_page = page
        start_idx = page * max_res
        self.display_list = results[start_idx: start_idx + max_res]
        self.highlight_index = 0
        self._hover_index = -1
        self.highlight_changed.emit(0)

        for i in range(9):
            if i < len(self.display_list):
                self.labels[i].setText(f"{i+1}. {self.display_list[i]}")
                self.labels[i].show()
            else:
                self.labels[i].hide()

        self.refresh_labels_style()
        self.adjustSize()          # 先定好尺寸，才能算出会不会超出屏幕

        # 现代输入法的做法：先把窗口挪到光标位置，再显示。
        # 以前是先显示、等后台查到光标再挪，所以会“先卡一下，然后跳过去”。
        placed = self.place_at_caret()
        if not self.isVisible():
            self.show()
        if not placed:
            self.caret_worker.request()   # 快路径拿不到光标时，才用后台线程兜底

    def set_highlight(self, index):
        """只改高亮（方向键在同一页里移动时用，不用重建候选）。"""
        if index < 0 or index >= len(self.display_list):
            return
        if self.highlight_index == index and self._hover_index < 0:
            return
        self.highlight_index = index
        # 注意：这里不再清掉 _hover_index —— 键盘和鼠标两个高亮要能同时存在
        self.refresh_labels_style()
        self.highlight_changed.emit(index)

    def _find_screen_for_physical_pos(self, x, y):
        try:
            for scr in QApplication.screens():
                r = scr.devicePixelRatio() or 1.0
                g = scr.geometry()
                phys_l = int(g.left() * r); phys_t = int(g.top() * r)
                phys_r = int((g.left() + g.width()) * r)
                phys_b = int((g.top() + g.height()) * r)
                if phys_l <= x < phys_r and phys_t <= y < phys_b:
                    return scr
        except Exception:
            pass
        return None

    def place_at_caret(self):
        """把窗口放到光标（闪烁的竖线）旁边，成功返回 True。

        用的都是 Win32/IME 的快路径，耗时在毫秒级，所以可以放在 show() 之前同步调用。
        """
        try:
            from core import get_caret_pos_fast
            pos = get_caret_pos_fast()
        except Exception:
            pos = None
        if not pos:
            return False
        self._move_to_physical(pos[0], pos[1])
        return True

    def _on_caret_ready(self, x, y):
        """后台兜底：快路径没拿到光标时，等它查到再挪一次。"""
        if not self.isVisible(): return
        if x == -1 and y == -1:
            return
        self._move_to_physical(x, y)

    def _move_to_physical(self, x, y):
        target_screen = self._find_screen_for_physical_pos(x, y)
        if not target_screen:
            target_screen = self.screen() or QApplication.primaryScreen()

        ratio = target_screen.devicePixelRatio() or 1.0
        lx = int(x / ratio); ly = int(y / ratio)
        geo = target_screen.availableGeometry()

        if lx + self.width() > geo.right(): lx = geo.right() - self.width() + 1
        if lx < geo.left(): lx = geo.left()
        if ly + self.height() > geo.bottom():
            ly = ly - self.height() - 20
            if ly < geo.top(): ly = geo.bottom() - self.height() + 1
        else:
            ly += 4

        if abs(self.pos().x() - lx) > 1 or abs(self.pos().y() - ly) > 1:
            self.move(lx, ly)

    def closeEvent(self, event):
        self.caret_worker.stop()
        super().closeEvent(event)


class PreviewLabel(QLabel):
    """预览里的一格：和真实候选窗用同一套绘制逻辑（高亮块、圆角、Win11 蓝色竖杠）。"""

    def __init__(self):
        super().__init__()
        self.state = "normal"
        self.pal = {}

    def set_state(self, state, pal):
        self.state = state
        self.pal = pal or {}
        self.update()

    def paintEvent(self, event):
        pal = self.pal or {}
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)

        if self.state != "normal" and pal:
            inset = pal.get("inset", 2)
            r = QRectF(self.rect()).adjusted(inset, inset, -inset, -inset)
            scale = max(0.0, min(1.0, float(pal.get("hl_scale", 100)) / 100.0))
            if scale < 1.0:
                dw = r.width() * (1.0 - scale) / 2.0
                dh = r.height() * (1.0 - scale) / 2.0
                r = QRectF(r.left() + dw, r.top() + dh, r.width() - 2 * dw, r.height() - 2 * dh)
            radius = float(pal.get("radius", 4.0))
            radius = min(radius, r.width() / 2.0, r.height() / 2.0)
            fill = pal["hl_bg"] if self.state == "key" else pal.get("hover_bg", pal["hl_bg"])
            fg = pal["hl_text"] if self.state == "key" else pal.get("hover_text", pal["hl_text"])

            p.setPen(Qt.NoPen)
            p.setBrush(QColor(fill))
            if radius > 0:
                p.drawRoundedRect(r, radius, radius)
            else:
                p.drawRect(r)

            if self.state == "key" and pal.get("bar") and pal.get("bar_ratio", 0) > 0:
                bw = float(pal.get("bar_w", 3.0))
                h = r.height() * float(pal["bar_ratio"])
                cy = r.center().y()
                p.setBrush(QColor(pal.get("bar_color", "#0078D7")))
                p.drawRoundedRect(QRectF(r.left() - bw / 2.0, cy - h / 2.0, bw, h), bw / 2.0, bw / 2.0)

            p.setPen(QColor(fg))
        else:
            p.setPen(QColor(pal.get("text", "#000000")))

        p.end()
        super().paintEvent(event)      # 文字交给 QLabel：字体、字号、颜色都走样式表


class PreviewWidget(QWidget):
    """用真实 QLabel 组装，尺寸/字体/样式和真实候选窗同源，保证预览一致。"""

    def __init__(self, engine):
        super().__init__()
        self.engine = engine
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setMinimumHeight(80)
        self.setAttribute(Qt.WA_StyledBackground, True)

        self.outer = QWidget(self)
        self.outer.setAttribute(Qt.WA_StyledBackground, True)   # 让预览也能画出候选框底色
        self.outer_layout = QHBoxLayout(self.outer)
        
        self.labels = []
        for i in range(3):
            lab = PreviewLabel()
            lab.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
            lab.hide()
            self.outer_layout.addWidget(lab)
            self.labels.append(lab)

        root = QVBoxLayout(self)
        root.setContentsMargins(10, 10, 10, 10)
        root.addWidget(self.outer, 0, Qt.AlignCenter)

    def update_preview(self, ui_style, custom_skin, font_size, max_results, box_size=50):
        preset = styled_for_box(get_style(ui_style, custom_skin if ui_style == "custom" else None), box_size)
        # 预览容器是 QWidget，替换类名选择器才能画出和候选窗一样的底色
        self.outer.setStyleSheet(preset["base"].replace("CandidateWindow", "QWidget"))

        left, top, right, bottom = preset["margins"]
        self.outer_layout.setContentsMargins(left, top, right, bottom)
        self.outer_layout.setSpacing(preset["spacing"])

        demo = ["example", "exactly", "explore"]
        count = min(max_results, len(demo))

        for i, lab in enumerate(self.labels):
            if i < count:
                lab.setText(f"{i+1}. {demo[i]}")
                fg = preset["hl_text"] if i == 0 else preset["text"]
                pad_y, pad_x = preset.get("pad", (4, 8))
                lab.setStyleSheet(
                    f"QLabel {{ padding: {pad_y}px {pad_x}px; font-size: {font_size}pt; "
                    f"color: {fg}; background: transparent; border: none; }}")
                lab.setAlignment(Qt.AlignCenter)
                lab.set_state("key" if i == 0 else "normal", preset)
                lab.show()
            else:
                lab.hide()

        self.outer_layout.invalidate()
        self.outer.adjustSize()
        self.updateGeometry()


class SettingsWindow(QWidget):
    def __init__(self, engine, candidate_ui, controller, first_run=False):
        super().__init__()
        self.engine = engine
        self.candidate_ui = candidate_ui
        self.controller = controller
        self._paused = False
        self._first_run = first_run
        self._typo_seen_version = self.engine.typo_version

        self.setMinimumSize(620, 740)
        self.resize(680, 820)
        self.init_ui()
        self.apply_language()

        # 拼写纠正记录“实时出现”：每秒只做一次版本号比较，停在别的页时直接跳过
        self._typo_timer = QTimer(self)
        self._typo_timer.setInterval(1000)
        self._typo_timer.timeout.connect(self._auto_refresh_typo_list)
        self._typo_timer.start()

        # 词库加载提示：只在“等加载”的时候跑定时器，加载完就停，几乎不占资源
        self._dict_last_count = len(self.engine.words)
        self._dict_waiting = False
        self._dict_timer = QTimer(self)
        self._dict_timer.setInterval(300)
        self._dict_timer.timeout.connect(self._poll_dict_state)
        if not self.engine.dict_loaded.is_set():
            self._show_dict_loading()

        self._reset_dirty_baseline()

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
            QComboBox:hover, QTextEdit:hover, QLineEdit:hover { border-color: #0078D4; }
            QCheckBox { spacing: 8px; }
            QGroupBox { border: 1px solid #E5E5E5; border-radius: 4px; margin-top: 8px; padding-top: 8px; font-weight: bold; }
            QGroupBox::title { subcontrol-origin: margin; left: 10px; padding: 0 4px; }
            QSlider::groove:horizontal { height: 4px; background: #CCCCCC; border-radius: 2px; }
            QSlider::handle:horizontal { background: #0078D4; width: 16px; height: 16px; margin: -6px 0; border-radius: 8px; }
            QSlider::handle:horizontal:hover { background: #005A9E; }
            QListWidget { border: 1px solid #E5E5E5; border-radius: 4px; background-color: #FFFFFF; }
            QListWidget::item { padding: 0px; margin: 0px; }
            QListWidget::item:selected { background-color: #E5F1FB; color: #333333; }
            /* 禁用态统一变灰（QWidget 上写死了 color，不禁用态单独指定会被覆盖） */
            QWidget:disabled { color: #B0B0B0; }
            QLabel:disabled, QCheckBox:disabled, QComboBox:disabled { color: #B0B0B0; }
            QPushButton:disabled { color: #B0B0B0; background-color: #F2F2F2; border-color: #E6E6E6; }
            QListWidget:disabled { color: #B0B0B0; background-color: #F7F7F7; border-color: #EDEDED; }
        """)

    def init_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(15, 15, 15, 15)
        self.tabs = QTabWidget()

        # ============ 常规页 ============
        self.w_gen = QWidget(); l_gen = QVBoxLayout(self.w_gen)
        l_gen.setSpacing(8); l_gen.setContentsMargins(20, 20, 20, 20)

        # 右上角“说明文档”：点开就是快速上手说明
        self.hl_doc = QHBoxLayout()
        self.btn_doc = QPushButton()
        self.btn_doc.clicked.connect(self.show_doc)
        self.hl_doc.addStretch(); self.hl_doc.addWidget(self.btn_doc)
        l_gen.addLayout(self.hl_doc)

        self.hl_lang = QHBoxLayout()
        self.lbl_lang = QLabel()
        self.lbl_lang.setTextFormat(Qt.RichText)
        self.combo_lang = PopupComboBox()
        for code, name in LANG_OPTIONS:
            self.combo_lang.addItem(name, code)
        self.combo_lang.setCurrentIndex(max(0, self.combo_lang.findData(self.engine.config["lang"])))
        self.combo_lang.popup_opened.connect(self._clear_first_run_dot)
        self.combo_lang.currentIndexChanged.connect(self.change_lang_preview)
        self.hl_lang.addWidget(self.lbl_lang); self.hl_lang.addWidget(self.combo_lang); self.hl_lang.addStretch()
        l_gen.addLayout(self.hl_lang)

        self.hl_hotkey = QHBoxLayout()
        self.lbl_hotkey = QLabel()
        t_hk = LANG_DICT[self.engine.config.get("lang", "zh")]
        self.edit_hotkey = HotkeyEdit(self.engine.config.get("pause_hotkey", ""),
                                      t_hk["hotkey_click"], t_hk["hotkey_press"])
        self.hl_hotkey.addWidget(self.lbl_hotkey)
        self.hl_hotkey.addWidget(self.edit_hotkey)
        self.hl_hotkey.addStretch()
        l_gen.addLayout(self.hl_hotkey)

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
        self.combo_max_res.currentIndexChanged.connect(self.update_preview)
        self.hl_len.addWidget(self.lbl_min_len); self.hl_len.addWidget(self.combo_min_len)
        self.hl_len.addWidget(self.lbl_max_res); self.hl_len.addWidget(self.combo_max_res); l_gen.addLayout(self.hl_len)

        # 复选框太多，按用途分成两组，每组两列，比原来一列拉 8 行清爽很多
        self.check_space = QCheckBox(); self.check_space.setChecked(self.engine.config["add_space"])
        self.check_enter_space = QCheckBox(); self.check_enter_space.setChecked(self.engine.config["enter_space"])
        self.check_undo = QCheckBox(); self.check_undo.setChecked(self.engine.config["undo_cap"])
        self.check_force_case = QCheckBox()   # 按 data/case_words.txt 强制大小写（默认开）
        self.check_force_case.setChecked(self.engine.config.get("force_case", True))
        self.check_force_case.setToolTip(CASE_WORDS_FILE)

        self.group_input = QGroupBox()
        g_input = QGridLayout(self.group_input)
        g_input.setContentsMargins(12, 18, 12, 10)
        g_input.setHorizontalSpacing(18)
        g_input.setVerticalSpacing(6)
        # 竖排：加空格 → 智能撤销 → Enter 加空格 → 专有名词大小写
        g_input.addWidget(self.check_space, 0, 0, 1, 2)
        g_input.addWidget(self.check_undo, 1, 0, 1, 2)
        g_input.addWidget(self.check_enter_space, 2, 0, 1, 2)
        g_input.addWidget(self.check_force_case, 3, 0, 1, 2)
        g_input.setColumnStretch(0, 1)
        g_input.setColumnStretch(1, 1)
        l_gen.addWidget(self.group_input)

        self.check_block_short = QCheckBox(); self.check_block_short.setChecked(self.engine.config["block_short_words"])
        self.check_ime = QCheckBox(); self.check_ime.setChecked(self.engine.config["skip_ime"])
        self.check_page_bracket = QCheckBox(); self.check_page_bracket.setChecked(self.engine.config.get("page_key_bracket", True))
        self.check_page_minus = QCheckBox(); self.check_page_minus.setChecked(self.engine.config.get("page_key_minus", True))

        self.group_compat = QGroupBox()
        g_compat = QGridLayout(self.group_compat)
        g_compat.setContentsMargins(12, 18, 12, 10)
        g_compat.setHorizontalSpacing(18)
        g_compat.setVerticalSpacing(6)
        g_compat.addWidget(self.check_block_short, 0, 0, 1, 2)
        g_compat.addWidget(self.check_ime, 1, 0, 1, 2)
        g_compat.addWidget(self.check_page_bracket, 2, 0)
        g_compat.addWidget(self.check_page_minus, 2, 1)
        g_compat.setColumnStretch(0, 1)
        g_compat.setColumnStretch(1, 1)
        l_gen.addWidget(self.group_compat)
        
        l_gen.addStretch()

        # ============ 外观页 ============
        self.w_ui = QWidget(); l_ui = QVBoxLayout(self.w_ui)
        l_ui.setSpacing(10); l_ui.setContentsMargins(20, 20, 20, 20)

        self.hl_style = QHBoxLayout(); self.lbl_style = QLabel()
        self.combo_style = QComboBox()
        t0 = LANG_DICT[self.engine.config.get("lang", "zh")]
        self.combo_style.addItem(t0["skin_win11"], "win11")
        self.combo_style.addItem(t0["skin_win10_new"], "win10_new")
        self.combo_style.addItem(t0["skin_win10_old"], "win10_old")
        self.combo_style.addItem(t0["skin_custom"], "custom")
        for i in range(self.combo_style.count()):
            if self.combo_style.itemData(i) == self.engine.config["ui_style"]:
                self.combo_style.setCurrentIndex(i)
        self.combo_style.currentIndexChanged.connect(self.on_style_changed)
        self.hl_style.addWidget(self.lbl_style); self.hl_style.addWidget(self.combo_style); l_ui.addLayout(self.hl_style)

        # 整体大小（框的留白）+ 字体大小：对四种皮肤都生效，字号大了框会自己撑高
        self.hl_box = QHBoxLayout(); self.lbl_box = QLabel()
        self.slider_box = QSlider(Qt.Horizontal); self.slider_box.setRange(0, 300)
        self.slider_box.setValue(int(self.engine.config.get("box_size", 50)))
        self.slider_box.valueChanged.connect(self.update_preview)
        self.hl_box.addWidget(self.lbl_box); self.hl_box.addWidget(self.slider_box)
        l_ui.addLayout(self.hl_box)

        self.hl_font = QHBoxLayout(); self.lbl_font = QLabel()
        self.slider_font = QSlider(Qt.Horizontal); self.slider_font.setRange(8, 24)
        self.slider_font.setValue(self.engine.config["font_size"])
        self.slider_font.valueChanged.connect(self.update_preview)
        self.hl_font.addWidget(self.lbl_font); self.hl_font.addWidget(self.slider_font)
        l_ui.addLayout(self.hl_font)

        self.custom_group = QGroupBox()
        self.custom_grid = QGridLayout(self.custom_group)
        self.custom_grid.setSpacing(10)
        self.custom_grid.setContentsMargins(12, 20, 12, 12)

        self.skin_labels = {}
        self.skin_inputs = {}
        t_skin = LANG_DICT[self.engine.config.get("lang", "zh")]
        keys = [("bg", t_skin["skin_bg"]), ("hl_bg", t_skin["skin_hl_bg"]),
                ("hl_text", t_skin["skin_hl_text"]), ("text", t_skin["skin_text"])]
        
        for row, (key, name) in enumerate(keys):
            lbl = QLabel(name)
            swatch = ColorSwatchButton(self.engine.custom_skin.get(key, "#FFFFFF"))
            edit = QLineEdit(self.engine.custom_skin.get(key, "#FFFFFF"))
            edit.setMaxLength(7)
            edit.setFixedWidth(80)
            
            swatch.color_changed.connect(lambda c, e=edit, k=key: self._on_swatch_color_changed(c, e, k))
            edit.textChanged.connect(lambda t, s=swatch, k=key: self._on_edit_color_changed(t, s, k))
            
            self.custom_grid.addWidget(lbl, row, 0)
            self.custom_grid.addWidget(swatch, row, 1)
            self.custom_grid.addWidget(edit, row, 2)
            
            self.skin_labels[key] = lbl
            self.skin_inputs[key] = (swatch, edit)

        self.lbl_hl_size = QLabel()
        self.slider_hl_size = QSlider(Qt.Horizontal)
        self.slider_hl_size.setRange(0, 100)
        self.slider_hl_size.setValue(int(self.engine.custom_skin.get("hl_scale", 100)))
        self.slider_hl_size.valueChanged.connect(self._on_hl_scale_changed)
        self.custom_grid.addWidget(self.lbl_hl_size, len(keys), 0)
        self.custom_grid.addWidget(self.slider_hl_size, len(keys), 1, 1, 3)

        self.btn_reset_skin = QPushButton()
        self.btn_reset_skin.setStyleSheet(DANGER_BTN_STYLE)
        self.btn_reset_skin.clicked.connect(self.reset_skin)
        self.custom_grid.addWidget(self.btn_reset_skin, len(keys) + 1, 0, 1, 4)

        self.custom_grid.setColumnStretch(3, 1)
        l_ui.addWidget(self.custom_group)

        self.lbl_preview = QLabel()
        l_ui.addWidget(self.lbl_preview)

        self.preview = PreviewWidget(self.engine)
        l_ui.addWidget(self.preview)

        l_ui.addStretch()

        # ============ 词库页 ============
        self.w_dict = QWidget(); l_dict = QVBoxLayout(self.w_dict)
        l_dict.setSpacing(10); l_dict.setContentsMargins(20, 20, 20, 20)

        self.hl_dict1 = QHBoxLayout()
        self.lbl_dict = QLabel()
        self.btn_change_dict = QPushButton()
        self.btn_change_dict.clicked.connect(self.change_dict)
        self.hl_dict1.addWidget(self.lbl_dict); self.hl_dict1.addWidget(self.btn_change_dict); l_dict.addLayout(self.hl_dict1)

        # 词库是后台加载的，这里显示“加载中/加载完成”，免得让人以为程序卡住了
        self.lbl_dict_status = QLabel()
        self.lbl_dict_status.setStyleSheet("color: #888888; font-size: 12px;")
        self.lbl_dict_status.hide()
        l_dict.addWidget(self.lbl_dict_status)

        self.hl_dict2 = QHBoxLayout()
        self.btn_import = QPushButton(); self.btn_import.clicked.connect(self.import_profile)
        self.btn_export = QPushButton(); self.btn_export.clicked.connect(self.export_profile)
        self.hl_dict2.addWidget(self.btn_import); self.hl_dict2.addWidget(self.btn_export); l_dict.addLayout(self.hl_dict2)

        self.hl_learn = QHBoxLayout()
        self.check_learn = QCheckBox(); self.check_learn.setChecked(self.engine.config["enable_learn"])
        self.btn_clear_learn = QPushButton()
        self.btn_clear_learn.setStyleSheet(DANGER_BTN_STYLE)
        self.btn_clear_learn.clicked.connect(self.clear_learn_data)
        self.hl_learn.addWidget(self.check_learn)
        self.hl_learn.addStretch()
        self.hl_learn.addWidget(self.btn_clear_learn)
        l_dict.addLayout(self.hl_learn)
        
        self.lbl_learn_tip = QLabel(); self.lbl_learn_tip.setStyleSheet("color: #888888; font-size: 12px;"); l_dict.addWidget(self.lbl_learn_tip)

        self.custom_words_group = QGroupBox()
        cw_layout = QVBoxLayout(self.custom_words_group)
        cw_layout.setContentsMargins(12, 20, 12, 12)
        cw_layout.setSpacing(6)

        self.custom_word_edit = CustomWordEdit(self.controller)
        self.custom_word_edit.returnPressed.connect(self.add_custom_word)
        cw_layout.addWidget(self.custom_word_edit)

        self.custom_word_list = QListWidget()
        cw_layout.addWidget(self.custom_word_list, 1)

        self.btn_clear_custom_words = QPushButton()
        self.btn_clear_custom_words.setStyleSheet(DANGER_BTN_STYLE)
        self.btn_clear_custom_words.clicked.connect(self.clear_custom_words)
        cw_layout.addWidget(self.btn_clear_custom_words)

        l_dict.addWidget(self.custom_words_group, 1)

        # ============ 拼写纠正页 ============
        self.w_typo = QWidget(); l_typo = QVBoxLayout(self.w_typo)
        l_typo.setSpacing(10); l_typo.setContentsMargins(20, 20, 20, 20)

        # 模糊匹配挪到这里：它是拼写纠正的开关，必须先开它，下面才有意义
        self.check_fuzzy = QCheckBox()
        self.check_fuzzy.setChecked(self.engine.config["fuzzy_match"])
        self.check_fuzzy.toggled.connect(self._update_typo_ui_state)
        l_typo.addWidget(self.check_fuzzy)

        self.check_typo = QCheckBox()
        self.check_typo.setChecked(self.engine.config.get("enable_typo_record", False))
        self.check_typo.toggled.connect(self._update_typo_ui_state)
        l_typo.addWidget(self.check_typo)

        self.hl_typo_threshold = QHBoxLayout()
        self.lbl_typo_threshold = QLabel()
        self.combo_typo_threshold = QComboBox()
        self.combo_typo_threshold.addItems([str(i) for i in range(1, 11)])
        self.combo_typo_threshold.setCurrentText(str(self.engine.config.get("typo_threshold", 3)))
        self.hl_typo_threshold.addWidget(self.lbl_typo_threshold)
        self.hl_typo_threshold.addWidget(self.combo_typo_threshold)
        self.hl_typo_threshold.addStretch()
        l_typo.addLayout(self.hl_typo_threshold)

        self.lbl_typo_help = QLabel()
        self.lbl_typo_help.setStyleSheet(
            "QLabel { color: #888888; font-size: 12px; } QLabel:disabled { color: #C8C8C8; }")
        l_typo.addWidget(self.lbl_typo_help)

        self.btn_clear_typo = QPushButton()
        self.btn_clear_typo.setStyleSheet(DANGER_BTN_STYLE)
        self.btn_clear_typo.clicked.connect(self.clear_typo_data)
        l_typo.addWidget(self.btn_clear_typo)

        self.typo_list = QListWidget()
        l_typo.addWidget(self.typo_list, 1)

        self._update_typo_ui_state()

        # ============ 隐私页 ============
        self.w_priv = QWidget(); l_priv = QVBoxLayout(self.w_priv)
        l_priv.setSpacing(12); l_priv.setContentsMargins(20, 20, 20, 20)
        self.check_pwd = QCheckBox(); self.check_pwd.setChecked(self.engine.config["disable_password"])
        self.group_priv = QGroupBox()
        g_priv = QVBoxLayout(self.group_priv)
        g_priv.setContentsMargins(12, 18, 12, 10)
        g_priv.addWidget(self.check_pwd)
        l_priv.addWidget(self.group_priv)
        l_priv.addStretch()

        self.tabs.addTab(self.w_gen, "")
        self.tabs.addTab(self.w_ui, "")
        self.tabs.addTab(self.w_dict, "")
        self.tabs.addTab(self.w_typo, "")
        self.tabs.addTab(self.w_priv, "")
        layout.addWidget(self.tabs)
        self.tabs.currentChanged.connect(self._on_tab_changed)

        # ============ 状态栏 ============
        # 绿点 + “运行中/已停止” + 红色电源键 作为一个整体居中，彼此紧挨着
        self.status_layout = QHBoxLayout()
        self.status_layout.setContentsMargins(0, 0, 0, 0)
        self.status_layout.setSpacing(0)

        self.status_indicator = QLabel()
        self.status_indicator.setFixedSize(10, 10)
        self.status_text = QLabel()

        self.btn_power = PowerButton()
        self.btn_power.clicked.connect(self.controller.toggle_pause)

        self.status_layout.addStretch()
        self.status_layout.addWidget(self.status_indicator)
        self.status_layout.addSpacing(5)
        self.status_layout.addWidget(self.status_text)
        self.status_layout.addSpacing(4)      # 图标往右让一个空格的宽度
        self.status_layout.addWidget(self.btn_power)
        self.status_layout.addStretch()

        # ============ 底部按钮 ============
        btn_layout = QHBoxLayout()
        btn_layout.setContentsMargins(0, 10, 0, 0)
        
        self.btn_reset = QPushButton()
        self.btn_reset.clicked.connect(self.restore_defaults)
        self.btn_reset.setStyleSheet(DANGER_BTN_STYLE)
        
        self.btn_save = QPushButton()
        self.btn_save.setStyleSheet("QPushButton { background-color: #0078D4; color: white; border: none; font-weight: bold; } QPushButton:hover { background-color: #106EBE; } QPushButton:pressed { background-color: #005A9E; }")
        self.btn_save.clicked.connect(self.save_all)
        
        btn_layout.addWidget(self.btn_reset)
        btn_layout.addStretch()
        btn_layout.addLayout(self.status_layout)
        btn_layout.addStretch()
        btn_layout.addWidget(self.btn_save)
        
        layout.addLayout(btn_layout)

        self.on_style_changed()
        self.update_status(self.controller.paused)
        self._refresh_custom_words_list()
        self._refresh_typo_list()

    def _show_dict_loading(self):
        """显示“正在加载词库…”并开始轮询加载状态。"""
        t = LANG_DICT[self.engine.config.get("lang", "zh")]
        self._dict_waiting = True
        self._dict_start = time.time()
        self.lbl_dict_status.setStyleSheet("color: #888888; font-size: 12px;")
        self.lbl_dict_status.setText(t["dict_loading"])
        self.lbl_dict_status.show()
        self._dict_timer.start()

    def _poll_dict_state(self):
        """轮询词库是否加载完：变了就提示“加载完成”，没变就直接收起提示。"""
        if not self.engine.dict_loaded.is_set():
            if not self._dict_waiting:
                self._show_dict_loading()
            return
        if not self._dict_waiting:
            return
        self._dict_waiting = False
        self._dict_timer.stop()
        t = LANG_DICT[self.engine.config.get("lang", "zh")]
        count = len(self.engine.words)
        if self.engine.dict_error:
            # 词库坏了/找不到：明确说一声，别让人以为是程序卡住
            self.lbl_dict_status.setStyleSheet("color: #D83B01; font-size: 12px;")
            self.lbl_dict_status.setText(t["dict_load_failed"].format(msg=self.engine.dict_error))
            self.lbl_dict_status.show()
        elif count != self._dict_last_count:
            # 词库真的变了才提示“加载完成”，没变就直接收起
            cost = round(time.time() - getattr(self, "_dict_start", time.time()), 1)
            self.lbl_dict_status.setStyleSheet("color: #888888; font-size: 12px;")
            self.lbl_dict_status.setText(t["dict_loaded"].format(n=count, s=cost))
            self.lbl_dict_status.show()
        else:
            self.lbl_dict_status.hide()
        self._dict_last_count = count

    def _reload_dictionary_with_hint(self):
        """重新加载词库，并顺手把“加载中”提示挂上。"""
        self.engine.reload_dictionary()
        self._show_dict_loading()

    def _collect_ui_state(self):
        """把界面上所有会影响配置的值收集成一个字典，用来判断“有没有改动”。"""
        return {
            "autostart": self.check_autostart.isChecked(),
            "trigger_delay": self.slider_delay.value(),
            "show_length": self.combo_min_len.currentText(),
            "max_results": self.combo_max_res.currentText(),
            "add_space": self.check_space.isChecked(),
            "enter_space": self.check_enter_space.isChecked(),
            "force_case": self.check_force_case.isChecked(),
            "fuzzy_match": self.check_fuzzy.isChecked(),
            "block_short_words": self.check_block_short.isChecked(),
            "undo_cap": self.check_undo.isChecked(),
            "skip_ime": self.check_ime.isChecked(),
            "page_key_bracket": self.check_page_bracket.isChecked(),
            "page_key_minus": self.check_page_minus.isChecked(),
            "enable_typo_record": self.check_typo.isChecked(),
            "typo_threshold": self.combo_typo_threshold.currentText(),
            "pause_hotkey": self.edit_hotkey.text().strip(),
            "ui_style": self.combo_style.currentData(),
            "font_size": self.slider_font.value(),
            "box_size": self.slider_box.value(),
            "enable_learn": self.check_learn.isChecked(),
            "disable_password": self.check_pwd.isChecked(),
            "skin": tuple(sorted(self._collect_skin_from_ui().items())),
        }

    def _reset_dirty_baseline(self):
        """记下“当前已保存的样子”，关窗口时拿它判断有没有改动。"""
        self._ui_baseline = self._collect_ui_state()

    def closeEvent(self, event):
        """点右上角 ✕：设置改过就问一句要不要保存，没改直接关。"""
        if self._collect_ui_state() == getattr(self, "_ui_baseline", None):
            event.accept()
            return
        t = LANG_DICT[self.engine.config.get("lang", "zh")]
        box = QMessageBox(self)
        box.setWindowTitle(t["title"])
        box.setText(t["confirm_close_save"])
        box.setIcon(QMessageBox.Question)
        btn_save = box.addButton(t["close_save"], QMessageBox.AcceptRole)
        btn_drop = box.addButton(t["close_no_save"], QMessageBox.DestructiveRole)
        box.addButton(t["cancel"], QMessageBox.RejectRole)
        box.setDefaultButton(btn_save)
        box.exec()
        clicked = box.clickedButton()
        if clicked == btn_save:
            self.save_all()          # 里面会把窗口收起来
            self._reset_dirty_baseline()
            event.accept()
        elif clicked == btn_drop:
            self._sync_ui_from_config()   # 丢掉这次改动，回到上次保存的样子
            self._reset_dirty_baseline()
            event.accept()
        else:
            event.ignore()

    def _clear_first_run_dot(self, index=None):
        if getattr(self, "_first_run", False):
            self._first_run = False
            self.apply_language()

    def _on_tab_changed(self, index):
        """切到“拼写纠正”页时立刻刷新一次，不用等 1 秒的定时器。"""
        if self.tabs.widget(index) is self.w_typo:
            self._refresh_typo_list()

    def _update_typo_ui_state(self, *args):
        """拼写纠正页的联动启用状态：

        1) 没勾“开启模糊匹配”→ 这一页下面全部置灰（没有模糊匹配就不会有拼错记录）；
        2) 勾了模糊匹配 → “记录拼错单词”才变成可用；
        3) 再勾上“记录拼错单词”→ 阈值、说明、清除按钮、列表才恢复正常。
        """
        fuzzy = self.check_fuzzy.isChecked()
        record = self.check_typo.isChecked()

        self.check_typo.setEnabled(fuzzy)

        on = fuzzy and record
        for w in (self.lbl_typo_threshold, self.combo_typo_threshold,
                  self.lbl_typo_help, self.btn_clear_typo, self.typo_list):
            w.setEnabled(on)

    def _make_list_row(self, text, on_delete, extra_text=""):
        """列表里的一行：左文字、右（可选）次数、最右 ✕，全部垂直居中。"""
        row = QWidget()
        # 行里的 QWidget/QLabel 默认会吃到窗口样式表的背景色，把列表的选中高亮盖住，
        # 所以这里显式设成透明（这就是自定义词汇、拼写纠正列表高亮不对的原因）
        row.setStyleSheet("QWidget { background: transparent; } QLabel { background: transparent; }")
        h = QHBoxLayout(row)
        h.setContentsMargins(6, 0, 6, 0)
        h.setSpacing(6)
        lab = QLabel(text)
        lab.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        h.addWidget(lab, 1)
        if extra_text:
            tip = QLabel(extra_text)
            tip.setStyleSheet("color: #888888; font-size: 12px;")
            tip.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            h.addWidget(tip, 0, Qt.AlignVCenter)
        btn = QPushButton("✕")
        btn.setFixedSize(22, 22)
        btn.setCursor(Qt.PointingHandCursor)
        btn.setStyleSheet(
            "QPushButton { color: #D83B01; border: none; background: transparent; "
            "font-weight: bold; font-size: 13px; padding: 0px; margin: 0px; min-width: 0px; }"
            "QPushButton:hover { color: #FF0000; }")
        t = LANG_DICT[self.engine.config.get("lang", "zh")]
        btn.setToolTip(t["delete_tip"])
        btn.clicked.connect(on_delete)
        h.addWidget(btn, 0, Qt.AlignVCenter)
        row.setFixedHeight(30)
        return row

    def _refresh_typo_list(self):
        """重建拼写纠正列表。

        界面上只显示“正确的单词”（同一个正确词合并成一条），不显示拼错的写法。
        列表里的 ✕ 会把指向这个正确词的所有记录一起删掉。
        """
        self.typo_list.clear()
        self._typo_seen_version = self.engine.typo_version

        groups = {}
        for info in self.engine.typo_data.values():
            if not isinstance(info, dict): continue
            correct = info.get("correct", "")
            if correct:
                groups[correct] = groups.get(correct, 0) + info.get("count", 0)

        # 按“被纠正次数”从多到少排：右边显示次数，✕ 把指向这个词的记录一起删掉
        t = LANG_DICT[self.engine.config.get("lang", "zh")]
        for correct, count in sorted(groups.items(), key=lambda x: (-x[1], x[0])):
            item = QListWidgetItem()
            row_widget = self._make_list_row(
                correct, lambda _, c=correct: self.delete_typo(c),
                t["typo_times"].format(n=count))
            item.setSizeHint(QSize(0, 30))
            self.typo_list.addItem(item)
            self.typo_list.setItemWidget(item, row_widget)

    def _auto_refresh_typo_list(self):
        """每秒看一眼：只有当前停在“拼写纠正”页、而且记录真的变了才重建列表。

        这样既做到“记录实时出现”，又不会每秒重建控件（开销基本可以忽略）。
        """
        if self.tabs.currentWidget() is not self.w_typo:
            return
        if self._typo_seen_version != self.engine.typo_version:
            self._refresh_typo_list()

    def showEvent(self, event):
        """每次打开设置窗口时先刷一次列表，保证看到的是最新记录。"""
        super().showEvent(event)
        self._refresh_typo_list()

    def delete_typo(self, correct_word):
        if self.engine.remove_typos_for(correct_word):
            self._refresh_typo_list()

    def ask_yes_no(self, text):
        """问一句“是/否”，两个按钮的文字用当前界面语言（系统自带的 Yes/No 是 OS 语言）。"""
        t = LANG_DICT[self.engine.config.get("lang", "zh")]
        box = QMessageBox(self)
        box.setWindowTitle(t["confirm_reset_title"])
        box.setText(text)
        box.setIcon(QMessageBox.Question)
        btn_yes = box.addButton(t["yes"], QMessageBox.YesRole)
        box.addButton(t["no"], QMessageBox.NoRole)
        box.exec()
        return box.clickedButton() == btn_yes

    def clear_typo_data(self):
        if not self.engine.typo_data: return
        t = LANG_DICT[self.engine.config.get("lang", "zh")]
        if not self.ask_yes_no(t["confirm_clear_typo_msg"]):
            return
        self.engine.clear_typos()
        self._refresh_typo_list()

    def _refresh_custom_words_list(self):
        self.custom_word_list.clear()
        for w in self.engine.config.get("custom_words", []):
            item = QListWidgetItem()
            row_widget = self._make_list_row(w, lambda _, word=w: self.delete_custom_word(word))
            item.setSizeHint(QSize(0, 30))
            self.custom_word_list.addItem(item)
            self.custom_word_list.setItemWidget(item, row_widget)

    def add_custom_word(self):
        text = self.custom_word_edit.text().strip().lower()
        t = LANG_DICT[self.engine.config.get("lang", "zh")]
        if not text:
            return
        if not WORD_RE.match(text):
            QMessageBox.warning(self, t["invalid_word_title"], t["invalid_word_msg"])
            return
        words = self.engine.config.setdefault("custom_words", [])
        if text in words:
            self.custom_word_edit.clear()
            return
        words.append(text)
        self.custom_word_edit.clear()
        self._refresh_custom_words_list()
        self._reload_dictionary_with_hint()
        self.engine.save_config()

    def delete_custom_word(self, word):
        words = self.engine.config.get("custom_words", [])
        if word in words:
            words.remove(word)
            self._refresh_custom_words_list()
            self._reload_dictionary_with_hint()
            self.engine.save_config()

    def clear_custom_words(self):
        if not self.engine.config.get("custom_words"): return
        t = LANG_DICT[self.engine.config.get("lang", "zh")]
        if not self.ask_yes_no(t["confirm_clear_custom_msg"]):
            return
        self.engine.config["custom_words"] = []
        self._refresh_custom_words_list()
        self._reload_dictionary_with_hint()
        self.engine.save_config()

    def clear_learn_data(self):
        t = LANG_DICT[self.engine.config.get("lang", "zh")]
        if self.ask_yes_no(t["confirm_clear_learn_msg"]):
            self.engine.learn_data = {}
            self.engine.save_learn()

    def reset_skin(self):
        t = LANG_DICT[self.engine.config.get("lang", "zh")]
        if self.ask_yes_no(t["confirm_reset_skin_msg"]):
            self.engine.custom_skin = DEFAULT_SKIN.copy()
            save_custom_skin(self.engine.custom_skin)
            for key, (swatch, edit) in self.skin_inputs.items():
                color = self.engine.custom_skin.get(key, "#FFFFFF")
                edit.blockSignals(True)
                edit.setText(color)
                edit.blockSignals(False)
                swatch.blockSignals(True)
                swatch.set_color(color)
                swatch.blockSignals(False)
            self._set_hl_scale_ui(self.engine.custom_skin.get("hl_scale", 100))
            self.update_preview()

    def _on_swatch_color_changed(self, color, edit, key):
        if edit.text() != color:
            edit.blockSignals(True)
            edit.setText(color)
            edit.blockSignals(False)
        self.engine.custom_skin[key] = color
        self.update_preview()

    def _on_edit_color_changed(self, text, swatch, key):
        if re.match(r'^#[0-9A-Fa-f]{6}$', text):
            if swatch.color() != text:
                swatch.blockSignals(True)
                swatch.set_color(text)
                swatch.blockSignals(False)
            self.engine.custom_skin[key] = text
            self.update_preview()

    def update_status(self, paused):
        self._paused = paused
        if paused:
            self.status_indicator.setStyleSheet("background-color: #888888; border-radius: 5px;")
        else:
            self.status_indicator.setStyleSheet("background-color: #4CAF50; border-radius: 5px;")
        self._refresh_status_text()

    def _refresh_status_text(self):
        t = LANG_DICT[self.engine.config.get("lang", "zh")]
        if getattr(self, '_paused', False):
            self.status_text.setText(t["status_stopped"])
            self.status_text.setStyleSheet("color: #888888; font-weight: bold;")
        else:
            self.status_text.setText(t["status_running"])
            self.status_text.setStyleSheet("color: #4CAF50; font-weight: bold;")

    def _collect_skin_from_ui(self):
        skin = {}
        for key, (swatch, edit) in self.skin_inputs.items():
            skin[key] = edit.text()
        skin["hl_scale"] = self.slider_hl_size.value()
        return skin

    def _on_hl_scale_changed(self, value):
        self.engine.custom_skin["hl_scale"] = value
        self.update_preview()

    def _set_hl_scale_ui(self, value):
        self.slider_hl_size.blockSignals(True)
        self.slider_hl_size.setValue(max(0, min(100, int(value))))
        self.slider_hl_size.blockSignals(False)

    def on_style_changed(self):
        is_custom = self.combo_style.currentData() == "custom"
        self.custom_group.setVisible(is_custom)
        self.update_preview()

    def update_preview(self):
        ui_style = self.combo_style.currentData()
        if ui_style == "custom":
            skin = self._collect_skin_from_ui()
        else:
            skin = self.engine.custom_skin
        try:
            max_res = int(self.combo_max_res.currentText())
        except (TypeError, ValueError):
            max_res = self.engine.config.get("max_results", 5)
        self.preview.update_preview(ui_style, skin, self.slider_font.value(), max_res,
                                    self.slider_box.value())

    def apply_language(self):
        lang = self.engine.config.get("lang", "zh")
        t = LANG_DICT[lang]
        self.setWindowTitle(t["title"])
        self.tabs.setTabText(0, t["tab_gen"]); self.tabs.setTabText(1, t["tab_ui"])
        self.tabs.setTabText(2, t["tab_dict"]); self.tabs.setTabText(3, t["tab_typo"]); self.tabs.setTabText(4, t["tab_priv"])
        if getattr(self, "_first_run", False):
            self.lbl_lang.setText(f'{t["lang"]} <span style="color:#FF0000;">●</span>')
        else:
            self.lbl_lang.setText(t["lang"])
        self.lbl_hotkey.setText(t["pause_hotkey"])
        self.edit_hotkey.set_lang_texts(t["hotkey_click"], t["hotkey_press"])
        self.check_autostart.setText(t["autostart"])
        self.lbl_delay.setText(t["delay"])
        self.lbl_min_len.setText(t["min_len"])
        self.lbl_max_res.setText(t["max_res"])
        self.check_space.setText(t["add_space"])
        self.check_enter_space.setText(t["enter_space"])
        self.check_force_case.setText(t["force_case"])
        self.check_fuzzy.setText(t["fuzzy"])
        self.check_block_short.setText(t["block_short"])
        self.check_undo.setText(t["undo_cap"])
        self.check_ime.setText(t["skip_ime"])
        self.check_page_bracket.setText(t["page_bracket"])
        self.check_page_minus.setText(t["page_minus"])
        self.lbl_style.setText(t["ui_style"])
        style_names = {"win11": t["skin_win11"], "win10_new": t["skin_win10_new"],
                       "win10_old": t["skin_win10_old"], "custom": t["skin_custom"]}
        for i in range(self.combo_style.count()):
            code = self.combo_style.itemData(i)
            if code in style_names:
                self.combo_style.setItemText(i, style_names[code])
        self.lbl_font.setText(t["font_size"])
        self.lbl_box.setText(t["box_size"])
        self.btn_doc.setText(t["doc_btn"])
        self.lbl_preview.setText(t["preview"])
        self.lbl_dict.setText(f"{t['dict_path']} {os.path.basename(resolve_path(self.engine.config['dict_path']))}")
        if getattr(self, "_dict_waiting", False) and hasattr(self, "lbl_dict_status"):
            self.lbl_dict_status.setText(t["dict_loading"])
        self.btn_change_dict.setText(t["change_dict"])
        self.btn_import.setText(t["import_prof"])
        self.btn_export.setText(t["export_prof"])
        self.check_learn.setText(t["enable_learn"])
        self.btn_clear_learn.setText(t["clear_learn"])
        self.lbl_learn_tip.setText(t["learn_tip"])
        self.check_pwd.setText(t["disable_pwd"])
        self.btn_save.setText(t["save_btn"])
        self.btn_reset.setText(t["reset_btn"])
        self.btn_reset_skin.setText(t["reset_skin"])
        self.btn_power.setToolTip(t["power_tip"])

        self.check_typo.setText(t["enable_typo"])
        self.lbl_typo_threshold.setText(t["typo_threshold"])
        self.lbl_typo_help.setText(t["typo_help"])
        self.btn_clear_typo.setText(t["clear_typo"])

        self.group_input.setTitle(t["group_input"])
        self.group_compat.setTitle(t["group_compat"])
        self.group_priv.setTitle(t["group_priv"])

        self.custom_group.setTitle(t["custom_skin_group"])
        self.skin_labels["bg"].setText(t["skin_bg"])
        self.skin_labels["hl_bg"].setText(t["skin_hl_bg"])
        self.skin_labels["hl_text"].setText(t["skin_hl_text"])
        self.skin_labels["text"].setText(t["skin_text"])
        self.lbl_hl_size.setText(t["hl_size"])

        self.custom_words_group.setTitle(t["custom_words_group"])
        self.custom_word_edit.setPlaceholderText(t["custom_word_placeholder"])
        self.btn_clear_custom_words.setText(t["clear_custom_words"])

        self._refresh_status_text()

    def show_doc(self):
        """弹出说明文档（只读文本，随界面语言切换）。"""
        t = LANG_DICT[self.engine.config.get("lang", "zh")]
        dlg = QDialog(self)
        dlg.setWindowTitle(t["doc_title"])
        dlg.resize(560, 480)
        lay = QVBoxLayout(dlg)
        view = QPlainTextEdit(dlg)
        view.setReadOnly(True)
        view.setPlainText(t["doc_text"])
        lay.addWidget(view)
        dlg.exec()

    def change_lang_preview(self):
        self.engine.update_config(
            {"lang": self.combo_lang.currentData() or "zh"})
        self.apply_language()

    def save_all(self):
        cfg = self.engine.config
        cfg["autostart"] = self.check_autostart.isChecked()
        cfg["trigger_delay"] = self.slider_delay.value()
        cfg["show_length"] = int(self.combo_min_len.currentText())
        cfg["max_results"] = int(self.combo_max_res.currentText())
        cfg["add_space"] = self.check_space.isChecked()
        cfg["enter_space"] = self.check_enter_space.isChecked()
        cfg["force_case"] = self.check_force_case.isChecked()
        cfg["fuzzy_match"] = self.check_fuzzy.isChecked()
        cfg["block_short_words"] = self.check_block_short.isChecked()
        cfg["undo_cap"] = self.check_undo.isChecked()
        cfg["skip_ime"] = self.check_ime.isChecked()
        cfg["page_key_bracket"] = self.check_page_bracket.isChecked()
        cfg["page_key_minus"] = self.check_page_minus.isChecked()
        cfg["enable_typo_record"] = self.check_typo.isChecked() and self.check_fuzzy.isChecked()
        cfg["typo_threshold"] = int(self.combo_typo_threshold.currentText())
        
        cfg["pause_hotkey"] = self.edit_hotkey.text().strip()
        cfg["ui_style"] = self.combo_style.currentData()
        cfg["font_size"] = self.slider_font.value()
        cfg["box_size"] = self.slider_box.value()
        cfg["enable_learn"] = self.check_learn.isChecked()
        cfg["disable_password"] = self.check_pwd.isChecked()
        cfg["use_custom_skin"] = (cfg["ui_style"] == "custom")

        skin = self._collect_skin_from_ui()
        self.engine.custom_skin.update(skin)
        save_custom_skin(self.engine.custom_skin)

        self.engine.save_config()
        set_autostart(cfg["autostart"])
        self._reload_dictionary_with_hint()
        self.candidate_ui.apply_style()
        if self.controller:
            self.controller.register_hotkey(cfg["pause_hotkey"])
        
        self._first_run = False
        self.apply_language()
        self._reset_dirty_baseline()
        self.hide()

    def restore_defaults(self):
        t = LANG_DICT[self.engine.config.get("lang", "zh")]
        if not self.ask_yes_no(t["confirm_reset_msg"]):
            return

        old_dict_path = self.engine.config.get("dict_path")
        old_custom_words = list(self.engine.config.get("custom_words", []))
        self.engine.config = DEFAULT_CONFIG.copy()
        if old_dict_path:
            self.engine.config["dict_path"] = old_dict_path
        if old_custom_words:
            self.engine.config["custom_words"] = old_custom_words
        self.engine.custom_skin = DEFAULT_SKIN.copy()
        save_custom_skin(self.engine.custom_skin)

        self.combo_lang.setCurrentIndex(max(0, self.combo_lang.findData(self.engine.config["lang"])))
        self.check_autostart.setChecked(self.engine.config["autostart"])
        self.slider_delay.setValue(self.engine.config["trigger_delay"])
        self.combo_min_len.setCurrentText(str(self.engine.config["show_length"]))
        self.combo_max_res.setCurrentText(str(self.engine.config["max_results"]))
        self.check_space.setChecked(self.engine.config["add_space"])
        self.check_enter_space.setChecked(self.engine.config["enter_space"])
        self.check_force_case.setChecked(self.engine.config.get("force_case", True))
        self.check_fuzzy.setChecked(self.engine.config["fuzzy_match"])
        self.check_block_short.setChecked(self.engine.config["block_short_words"])
        self.check_undo.setChecked(self.engine.config["undo_cap"])
        self.check_ime.setChecked(self.engine.config["skip_ime"])
        self.check_page_bracket.setChecked(self.engine.config["page_key_bracket"])
        self.check_page_minus.setChecked(self.engine.config["page_key_minus"])
        self.check_typo.setChecked(self.engine.config["enable_typo_record"])
        self.combo_typo_threshold.setCurrentText(str(self.engine.config["typo_threshold"]))
        
        self.edit_hotkey.setText(self.engine.config["pause_hotkey"])
        for i in range(self.combo_style.count()):
            if self.combo_style.itemData(i) == self.engine.config["ui_style"]:
                self.combo_style.setCurrentIndex(i); break
        self.slider_font.setValue(self.engine.config["font_size"])
        self.slider_box.setValue(int(self.engine.config.get("box_size", 50)))
        self.check_learn.setChecked(self.engine.config["enable_learn"])
        self.check_pwd.setChecked(self.engine.config["disable_password"])

        for key, (swatch, edit) in self.skin_inputs.items():
            color = self.engine.custom_skin.get(key, "#FFFFFF")
            edit.blockSignals(True)
            edit.setText(color)
            edit.blockSignals(False)
            swatch.blockSignals(True)
            swatch.set_color(color)
            swatch.blockSignals(False)
        self._set_hl_scale_ui(self.engine.custom_skin.get("hl_scale", 100))

        try: set_autostart(self.engine.config["autostart"])
        except Exception as e: print(f"[警告] 同步开机自启动失败: {e}")
        self.engine.save_config()

        if self.controller:
            self.controller.register_hotkey(self.engine.config["pause_hotkey"])

        self._refresh_custom_words_list()
        self.on_style_changed()
        self._reset_dirty_baseline()

    def change_dict(self):
        t = LANG_DICT[self.engine.config.get("lang", "zh")]
        default_dir = DATA_DIR if os.path.exists(DATA_DIR) else BASE_DIR
        file_path, _ = QFileDialog.getOpenFileName(self, t["dlg_choose_dict"], default_dir, t["filter_txt"])
        if file_path:
            self.engine.config["dict_path"] = make_portable_path(file_path)
            self._reload_dictionary_with_hint()
            self.lbl_dict.setText(f"{LANG_DICT[self.engine.config['lang']]['dict_path']} {os.path.basename(file_path)}")
            self.engine.save_config()

    def _sync_ui_from_config(self):
        """把 engine.config 的当前值回填到界面控件上。

        导入配置后用它刷新界面即可；以前是直接 self.__init__ 重建整个窗口，
        旧控件挂在窗口下面不会被释放，每导入一次就多占一份内存。
        """
        cfg = self.engine.config
        self.combo_lang.blockSignals(True)
        self.combo_lang.setCurrentIndex(max(0, self.combo_lang.findData(cfg.get("lang", "zh"))))
        self.combo_lang.blockSignals(False)
        self.check_autostart.setChecked(cfg["autostart"])
        self.slider_delay.setValue(cfg["trigger_delay"])
        self.combo_min_len.setCurrentText(str(cfg["show_length"]))
        self.combo_max_res.setCurrentText(str(cfg["max_results"]))
        self.check_space.setChecked(cfg["add_space"])
        self.check_enter_space.setChecked(cfg["enter_space"])
        self.check_force_case.setChecked(cfg.get("force_case", True))
        self.check_fuzzy.setChecked(cfg["fuzzy_match"])
        self.check_block_short.setChecked(cfg["block_short_words"])
        self.check_undo.setChecked(cfg["undo_cap"])
        self.check_ime.setChecked(cfg["skip_ime"])
        self.check_page_bracket.setChecked(cfg["page_key_bracket"])
        self.check_page_minus.setChecked(cfg["page_key_minus"])
        self.check_typo.setChecked(cfg["enable_typo_record"])
        self.combo_typo_threshold.setCurrentText(str(cfg["typo_threshold"]))
        self.edit_hotkey.setText(cfg["pause_hotkey"])

        self.combo_style.blockSignals(True)
        for i in range(self.combo_style.count()):
            if self.combo_style.itemData(i) == cfg["ui_style"]:
                self.combo_style.setCurrentIndex(i)
                break
        self.combo_style.blockSignals(False)

        self.slider_font.setValue(cfg["font_size"])
        self.slider_box.setValue(cfg.get("box_size", 50))
        self.check_learn.setChecked(cfg["enable_learn"])
        self.check_pwd.setChecked(cfg["disable_password"])

        for key, (swatch, edit) in self.skin_inputs.items():
            color = self.engine.custom_skin.get(key, "#FFFFFF")
            edit.blockSignals(True)
            edit.setText(color)
            edit.blockSignals(False)
            swatch.blockSignals(True)
            swatch.set_color(color)
            swatch.blockSignals(False)
        self._set_hl_scale_ui(self.engine.custom_skin.get("hl_scale", 100))

        self.apply_language()
        self._refresh_custom_words_list()
        self._refresh_typo_list()
        self.on_style_changed()
        self.update_status(self.controller.paused)
        self._reset_dirty_baseline()

    def import_profile(self):
        """导入配置：一个文件里包含配置、皮肤、使用频率、拼写纠正、自定义词汇，不包含主词库内容。"""
        t = LANG_DICT[self.engine.config.get("lang", "zh")]
        file_path, _ = QFileDialog.getOpenFileName(self, t["dlg_import"], "", t["filter_profile"])
        if not file_path:
            return
        try:
            data = load_json(file_path, {})
            if not isinstance(data, dict) or not any(
                    k in data for k in ("config", "custom_skin", "learn_data", "typo_data")):
                QMessageBox.warning(self, t["dlg_err"], t["msg_import_invalid"])
                return
            if isinstance(data.get("config"), dict):
                self.engine.config = normalize_config({**self.engine.config, **data["config"]})
            if isinstance(data.get("custom_skin"), dict):
                skin = DEFAULT_SKIN.copy()
                for key in DEFAULT_SKIN:
                    value = data["custom_skin"].get(key)
                    if key == "hl_scale":
                        if isinstance(value, (int, float)) and not isinstance(value, bool):
                            skin["hl_scale"] = max(0, min(100, int(value)))
                    elif isinstance(value, str) and re.match(r'^#[0-9A-Fa-f]{6}$', value):
                        skin[key] = value
                self.engine.custom_skin = skin
                save_custom_skin(self.engine.custom_skin)
            if "learn_data" in data:
                self.engine.learn_data = self.engine._normalize_learn(data["learn_data"])
                self.engine.save_learn()
            if "typo_data" in data:
                self.engine.typo_data = self.engine._normalize_typo(data["typo_data"])
                self.engine.save_typo()
            self.engine.save_config()
            QMessageBox.information(self, t["dlg_ok"], t["msg_import_ok"])
            self._sync_ui_from_config()          # 刷新现有控件，不再重建窗口
            if self.controller:
                self.controller.register_hotkey(self.engine.config.get("pause_hotkey", ""))
            self.candidate_ui.apply_style()      # 导入的皮肤立刻生效
            self._reload_dictionary_with_hint()  # 新配置里的词库路径/过滤规则要重新加载才生效
            self.hide()
        except Exception as e:
            QMessageBox.critical(self, t["dlg_err"], t["msg_import_fail"].format(e=e))

    def export_profile(self):
        """导出配置：所有信息写进一个文本文件；不会导出主词库本身。"""
        t = LANG_DICT[self.engine.config.get("lang", "zh")]
        file_path, _ = QFileDialog.getSaveFileName(
            self, t["dlg_export"], "EnglishAutoComplete_config.json", t["filter_profile"])
        if not file_path:
            return
        try:
            data = {
                "app": "EnglishAutoComplete",
                "format": 1,
                "config": self.engine.config,
                "custom_skin": self.engine.custom_skin,
                "learn_data": self.engine.learn_data,
                "typo_data": self.engine.typo_data,
            }
            save_json(file_path, data)
            QMessageBox.information(self, t["dlg_ok"], t["msg_export_ok"])
        except Exception as e:
            QMessageBox.critical(self, t["dlg_err"], t["msg_export_fail"].format(e=e))
#============ui.py==========
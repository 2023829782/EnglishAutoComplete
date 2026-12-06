#============main.py==========
import sys
import os
import json
import ctypes
from PySide6.QtWidgets import QApplication
from PySide6.QtGui import QIcon
from PySide6.QtCore import Qt

from controller import AppController
from core import BASE_DIR, CONFIG_FILE, LANG_DICT


def _ui_text():
    """读一下配置里的界面语言，让“已在运行”的提示也用对应语言。"""
    try:
        with open(CONFIG_FILE, "r", encoding="utf-8") as f:
            lang = json.load(f).get("lang", "zh")
    except Exception:
        lang = "zh"
    return LANG_DICT.get(lang, LANG_DICT["zh"])


if __name__ == "__main__":
    _mutex = ctypes.windll.kernel32.CreateMutexW(None, False, "EnglishAutoComplete_Mutex_v1")
    if ctypes.windll.kernel32.GetLastError() == 183:
        t = _ui_text()
        ctypes.windll.user32.MessageBoxW(0, t["already_running"], "EnglishAutoComplete", 0x40)
        sys.exit(0)

    try:
        if ctypes.windll.shell32.IsUserAnAdmin() == 0:
            print("[提示] 当前为普通权限运行；如需覆盖管理员程序窗口，请以管理员身份运行。 "
                  "/ Tip: running without administrator rights; run as administrator "
                  "to cover elevated windows.")
    except Exception:
        pass

    QApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication(sys.argv)
    
    app_icon_path = os.path.join(BASE_DIR, "assets", "app_icon.png")
    if os.path.exists(app_icon_path):
        app.setWindowIcon(QIcon(app_icon_path))
        
    app.setQuitOnLastWindowClosed(False)
    controller = AppController(app)
    sys.exit(app.exec())
#============main.py==========

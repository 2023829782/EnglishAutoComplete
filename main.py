import sys
import os
import ctypes
from PySide6.QtWidgets import QApplication
from PySide6.QtGui import QIcon
from PySide6.QtCore import Qt

from controller import AppController
from core import BASE_DIR

# ================== 程序入口 ==================
if __name__ == "__main__":
    # 互斥锁防止多开
    _mutex = ctypes.windll.kernel32.CreateMutexW(None, False, "EnglishAutoComplete_Mutex_v1")
    if ctypes.windll.kernel32.GetLastError() == 183:
        ctypes.windll.user32.MessageBoxW(0, "EnglishAutoComplete 已在运行中。", "EnglishAutoComplete", 0x40)
        sys.exit(0)

    # 检测管理员权限
    try:
        if ctypes.windll.shell32.IsUserAnAdmin() == 0:
            print("[提示] 当前为普通权限运行。如需覆盖管理员程序窗口，请『以管理员身份运行』。")
    except Exception:
        pass

    QApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication(sys.argv)
    
    # 设置应用主窗口图标
    app_icon_path = os.path.join(BASE_DIR, "assets", "app_icon.png")
    if os.path.exists(app_icon_path):
        app.setWindowIcon(QIcon(app_icon_path))
        
    app.setQuitOnLastWindowClosed(False)
    controller = AppController(app)
    sys.exit(app.exec())
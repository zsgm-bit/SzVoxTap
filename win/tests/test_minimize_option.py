"""最小化行为配置归一化：默认系统托盘，只有显式 taskbar 才收进任务栏。"""
from voxtap_win.gui import normalize_minimize_mode


def test_normalize_minimize_mode():
    assert normalize_minimize_mode("tray") == "tray"
    assert normalize_minimize_mode(" TRAY ") == "tray"
    assert normalize_minimize_mode("taskbar") == "taskbar"
    assert normalize_minimize_mode(" TASKBAR ") == "taskbar"
    assert normalize_minimize_mode("") == "tray"
    assert normalize_minimize_mode(None) == "tray"
    assert normalize_minimize_mode("weird") == "tray"

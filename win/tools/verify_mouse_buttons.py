"""轮询 GetAsyncKeyState，观察鼠标三键的真实按下/抬起事件。

不装全局钩子（钩子需要消息循环，容易在非交互环境里失效），
直接高频轮询异步键状态，SendInput 注入的按键同样会反映在这里。
"""
import ctypes
import sys
import time

user32 = ctypes.WinDLL("user32", use_last_error=True)
GetAsyncKeyState = user32.GetAsyncKeyState
GetAsyncKeyState.restype = ctypes.c_short
GetAsyncKeyState.argtypes = [ctypes.c_int]

VK = {
    0x01: "LEFT",
    0x02: "RIGHT",
    0x04: "MIDDLE",
    0x05: "XBUTTON1",
    0x06: "XBUTTON2",
}

seconds = float(sys.argv[1]) if len(sys.argv) > 1 else 10.0
state = {k: False for k in VK}
t0 = time.time()
print(f"listening {seconds}s ...", flush=True)

while time.time() - t0 < seconds:
    for vk, name in VK.items():
        down = bool(GetAsyncKeyState(vk) & 0x8000)
        if down != state[vk]:
            state[vk] = down
            print(f"[{time.time() - t0:6.3f}] {name} {'DOWN' if down else 'UP'}", flush=True)
    time.sleep(0.004)

print("done", flush=True)

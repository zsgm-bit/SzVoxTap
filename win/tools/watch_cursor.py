"""采样 GetCursorPos，观察慢速拖动时指针是否连续移动（而非停顿后跳一下）。

用法：先启动本脚本，再在手机上做慢速拖动。
输出每个采样点的 (x, y)，并给出「停顿段」统计：连续多少个采样点位移为 0。
"""
import ctypes
import sys
import time

user32 = ctypes.WinDLL("user32", use_last_error=True)


class POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


seconds = float(sys.argv[1]) if len(sys.argv) > 1 else 12.0
interval = 0.03  # 30ms 采样

pts = []
t0 = time.time()
while time.time() - t0 < seconds:
    p = POINT()
    user32.GetCursorPos(ctypes.byref(p))
    pts.append((round(time.time() - t0, 3), p.x, p.y))
    time.sleep(interval)

print(f"samples={len(pts)} start={pts[0][1:]}, end={pts[-1][1:]}")
print(f"total dx={pts[-1][1] - pts[0][1]}, dy={pts[-1][2] - pts[0][2]}")

# 统计停顿：连续位移为 0 的采样点
run = 0
max_run = 0
runs = []
for i in range(1, len(pts)):
    if pts[i][1] == pts[i - 1][1] and pts[i][2] == pts[i - 1][2]:
        run += 1
    else:
        if run:
            runs.append(run)
        max_run = max(max_run, run)
        run = 0
if run:
    runs.append(run)
    max_run = max(max_run, run)
print(f"stall_runs={len(runs)} max_stall_samples={max_run} "
      f"(={max_run * interval * 1000:.0f}ms)")
print("moving_samples=%d/%d" % (len(pts) - 1 - sum(runs), len(pts) - 1))

# 打印前 40 个点，便于肉眼确认是否平滑
for t, x, y in pts[:40]:
    print(f"  {t:6.3f}  {x:5d} {y:5d}")

import 'dart:async';

import 'package:flutter/services.dart';
import 'package:material_ui/material_ui.dart';

import '../services/app_settings.dart';
import '../services/hid_service.dart';

/// 触控板手势（简洁版）：
/// - 单指移动 → 光标
/// - 双指滑动 → 滚轮
/// - **单指轻点** → 左键
/// - **双指轻点** → 右键
/// - **三指轻点** → 中键
/// - **单指按住不动**（时长可在设置里调，默认 2s）→ 右键
/// - 长按后移动 → 左键拖拽
/// - 整块圆角深色背景，无分割线、无按键文字
class Touchpad extends StatefulWidget {
  const Touchpad({super.key});

  @override
  State<Touchpad> createState() => _TouchpadState();
}

class _TouchpadState extends State<Touchpad> {
  Offset _lastFocal = Offset.zero;
  bool _dragging = false;
  int _pointers = 0;
  double? _tapStartX;
  double? _tapStartY;
  int _tapStartPointer = -1;
  int _tapPeakPointers = 0;   // 点击期间峰值手指数 → 决定点哪个键
  bool _tapClaimed = false;
  bool _anyScroll = false;    // 本次手势是否产生过滚轮
  Timer? _holdTimer;          // 按住不动计时 → 右键
  bool _moved = false;        // 本次手势是否移动过

  bool _leftDown = false;

  // 没按下过就不要发抬起：之前每次手势结束都无条件发 button(left,false)，
  // 电脑端会收到一堆"凭空松开左键"，正在用鼠标拖东西时会被打断。
  Future<void> _startDrag() async {
    if (_leftDown) return;
    _leftDown = true;
    await HidService.instance.button('left', true);
  }

  Future<void> _endDrag() async {
    if (!_leftDown) return;
    _leftDown = false;
    await HidService.instance.button('left', false);
  }

  void _cancelHold() {
    _holdTimer?.cancel();
    _holdTimer = null;
  }

  /// 单指按住不动到设定时长 → 右键（左键拖拽状态先释放）
  void _startHold() {
    _cancelHold();
    _moved = false;
    final ms = AppSettings.instance.longPressMs;
    _holdTimer = Timer(Duration(milliseconds: ms), () {
      if (!mounted || _moved || _pointers != 1) return;
      _endDrag();
      _tapClick(2);
      _tapClaimed = true;
    });
  }

  Future<void> _tapClick(int button) async {
    _vibe();
    final name = button == 1 ? 'left' : (button == 2 ? 'right' : 'middle');
    await HidService.instance.button(name, true);
    await Future.delayed(const Duration(milliseconds: 50));
    await HidService.instance.button(name, false);
  }

  void _vibe() => HapticFeedback.lightImpact();

  @override
  void dispose() {
    _cancelHold();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final hid = HidService.instance;
    return AnimatedBuilder(
      animation: hid,
      builder: (context, _) {
        return Container(
          decoration: BoxDecoration(
            color: const Color(0xFF15171C),
            borderRadius: BorderRadius.circular(22),
            border: Border.all(
              color: hid.ready
                  ? const Color(0xFF26B36B).withValues(alpha: 0.4)
                  : const Color(0xFF2A2F3A),
              width: hid.ready ? 1.5 : 1,
            ),
          ),
          child: ClipRRect(
            borderRadius: BorderRadius.circular(22),
            child: Listener(
              onPointerDown: (evt) {
                _pointers++;
                if (_pointers > _tapPeakPointers) {
                  _tapPeakPointers = _pointers;
                }
                if (_tapStartPointer < 0) {
                  _tapStartPointer = evt.pointer;
                  _tapStartX = evt.localPosition.dx;
                  _tapStartY = evt.localPosition.dy;
                  _tapClaimed = false;
                  _anyScroll = false;
                }
              },
              onPointerUp: (evt) {
                _pointers = (_pointers - 1).clamp(0, 9);
                if (_pointers == 0) _cancelHold();
                if (evt.pointer == _tapStartPointer) {
                  final wasClaimed = _tapClaimed;
                  final wasScroll = _anyScroll;
                  final peak = _tapPeakPointers;
                  _tapStartPointer = -1;
                  _tapStartX = null;
                  _tapStartY = null;
                  _tapPeakPointers = 0;
                  _anyScroll = false;
                  // 只有整个手势结束时（pointers==0）才判定点击
                  if (_pointers == 0 && !wasClaimed && !wasScroll && peak > 0) {
                    Future.delayed(Duration.zero, () {
                      switch (peak) {
                        case 1: _tapClick(1); break;   // 左键
                        case 2: _tapClick(2); break;   // 右键
                        default: _tapClick(3); break;  // 中键（三指+）
                      }
                    });
                  }
                }
              },
              onPointerCancel: (evt) {
                _pointers = (_pointers - 1).clamp(0, 9);
                if (evt.pointer == _tapStartPointer) {
                  _tapStartPointer = -1;
                  _tapStartX = null;
                  _tapStartY = null;
                  _tapPeakPointers = 0;
                }
              },
              child: GestureDetector(
                behavior: HitTestBehavior.opaque,
                onScaleStart: (details) {
                  _lastFocal = details.focalPoint;
                  _dragging = false;
                  _tapClaimed = true;
                  if (details.pointerCount == 1) _startHold();
                },
                onScaleUpdate: (details) {
                  final delta = details.focalPoint - _lastFocal;
                  _lastFocal = details.focalPoint;
                  if (details.pointerCount >= 2) {
                    _cancelHold();
                    if (delta.dy.abs() > 1) {
                      hid.scroll(delta.dy);
                      _anyScroll = true;
                    }
                    _tapClaimed = true;
                  } else if (delta.distance > 0.8) {
                    _cancelHold();
                    _moved = true;
                    _tapClaimed = true;
                    _dragging = true;
                    hid.move(delta.dx, delta.dy);
                  }
                },
                onScaleEnd: (_) {
                  _cancelHold();
                  _dragging = false;
                  _endDrag();
                },
                onLongPressStart: (_) { _tapClaimed = true; _startDrag(); },
                onLongPressEnd: (_) => _endDrag(),
                child: Stack(
                  children: [
                    // 顶部状态点
                    Positioned(
                      left: 16, top: 14,
                      child: Row(
                        children: [
                          Container(width: 6, height: 6,
                            decoration: BoxDecoration(
                              color: hid.ready
                                  ? const Color(0xFF26B36B)
                                  : const Color(0xFF5E6675),
                              shape: BoxShape.circle,
                            )),
                          const SizedBox(width: 6),
                          Text(
                            !hid.enabled
                                ? '触控板 · 已关闭'
                                : hid.channel == 'bt'
                                    ? '触控板 · 蓝牙'
                                    : hid.channel == 'tcp'
                                        ? '触控板 · 直连'
                                        : '触控板 · 未连接',
                            style: TextStyle(fontSize: 12,
                              color: hid.ready
                                  ? const Color(0xFF6BE3A2)
                                  : const Color(0xFF6E7686)),
                          ),
                        ],
                      ),
                    ),
                    // 中心淡图标
                    Center(
                      child: Icon(
                        _dragging ? Icons.pan_tool_alt : Icons.touch_app_outlined,
                        size: 44, color: const Color(0xFF2C313A),
                      ),
                    ),
                    // 底部极淡手势提示（小字，透明度过低基本看不到）
                    Positioned(
                      left: 0, right: 0, bottom: 10,
                      child: Center(
                        child: Text(
                          '单指点击左键 · 双指右键 · 三指中键 · 按住不动右键',
                          style: TextStyle(
                            fontSize: 10,
                            color: const Color(0xFF39404D).withValues(alpha: 0.8),
                          ),
                        ),
                      ),
                    ),
                  ],
                ),
              ),
            ),
          ),
        );
      },
    );
  }
}

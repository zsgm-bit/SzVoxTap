import 'dart:async';
import 'dart:math' as math;

import 'package:flutter/services.dart';
import 'package:material_ui/material_ui.dart';

import '../services/app_settings.dart';
import '../services/hid_service.dart';
import 'mouse_buttons.dart';

/// 触控板手势（可配置版）：
///
/// - 单指移动 → 光标
/// - 双指滑动 → 滚轮
/// - **单指轻点 → 左键**（唯一默认开启的点击手势，与系统手势零冲突）
/// - 单指按住不动 → 长按动作（默认右键，时长可调）
/// - 双指 / 三指轻点 → 默认关闭（MIUI 等系统会抢双指识屏、三指截屏）
///
/// 中键/右键请用触控板下方的鼠标三键条，那条路径完全不经过系统手势识别，
/// 任何机型都不会冲突。
///
/// 实现上只用 [Listener] 原始指针事件，不参与 Flutter 手势竞技场：
/// 上一版混用 GestureDetector.onScale* 与 Listener，多指点击经常被
/// scale 识别器抢走导致「三指点了没反应」。
class Touchpad extends StatefulWidget {
  const Touchpad({super.key});

  @override
  State<Touchpad> createState() => _TouchpadState();
}

class _TouchpadState extends State<Touchpad> {
  /// 当前按下的手指位置（pointer id → 本地坐标）
  final Map<int, Offset> _pos = <int, Offset>{};

  Timer? _holdTimer;
  DateTime _downAt = DateTime.now();
  int _peak = 0;        // 本次手势峰值手指数
  double _travel = 0;   // 单指累计移动距离（判断是点还是划）
  bool _scrolled = false;
  bool _claimed = false; // 长按已消费本次手势

  static const _slop = 8.0;   // 超过这个位移就不算「点」
  static const _tapMs = 320;  // 点按最长时长

  @override
  void dispose() {
    _holdTimer?.cancel();
    super.dispose();
  }

  void _cancelHold() {
    _holdTimer?.cancel();
    _holdTimer = null;
  }

  /// 按住不动到设定时长 → 执行长按动作（默认右键）
  void _startHold() {
    _cancelHold();
    final ms = AppSettings.instance.longPressMs;
    _holdTimer = Timer(Duration(milliseconds: ms), () {
      if (!mounted || _claimed || _scrolled) return;
      if (_pos.length != 1 || _travel > _slop) return;
      final action = AppSettings.instance.longPressAction;
      if (action == 'off') return;
      _claimed = true;
      _tapClick(action);
    });
  }

  /// 手势 → 鼠标键。返回 null 表示该手势被关闭。
  String? _actionForFingers(int fingers) {
    final s = AppSettings.instance;
    if (fingers <= 1) return 'left';
    if (fingers == 2) {
      return s.twoFingerClick == 'off' ? null : s.twoFingerClick;
    }
    return s.threeFingerClick == 'off' ? null : s.threeFingerClick;
  }

  Future<void> _tapClick(String name) async {
    if (!HidService.instance.ready) return;
    HapticFeedback.lightImpact();
    await HidService.instance.button(name, true);
    await Future.delayed(const Duration(milliseconds: 45));
    await HidService.instance.button(name, false);
  }

  void _resetGesture() {
    _peak = 0;
    _travel = 0;
    _scrolled = false;
    _claimed = false;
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
            // 三键条放在卡片内部底部：手指落在按钮上时不会再被触控板的
            // Listener 当成「拖动/点按」，否则一次点击会同时产生左键和拖拽。
            child: Column(
              children: [
                Expanded(
                  child: Listener(
                    behavior: HitTestBehavior.opaque,
                    onPointerDown: (evt) {
                      _pos[evt.pointer] = evt.localPosition;
                      if (_pos.length == 1) {
                        _resetGesture();
                        _downAt = DateTime.now();
                        _peak = 1;
                        _startHold();
                      } else {
                        // 第二根手指落下：不再是「按住不动」，也不再是单指点按
                        _cancelHold();
                        _peak = math.max(_peak, _pos.length);
                      }
                    },
                    onPointerMove: (evt) {
                      final prev = _pos[evt.pointer];
                      if (prev == null) return;
                      _pos[evt.pointer] = evt.localPosition;
                      final d = evt.localPosition - prev;

                      if (_pos.length >= 2) {
                        // 双指滑动 = 滚轮。手指一多就不再是「按住不动」
                        _cancelHold();
                        _travel += d.distance;
                        if (d.dy.abs() >= 1.2) {
                          _scrolled = true;
                          unawaited(hid.scroll(d.dy));
                        }
                        return;
                      }

                      if (d.distance == 0) return;
                      _travel += d.distance;
                      if (_travel > _slop) _cancelHold();
                      unawaited(hid.move(d.dx, d.dy));
                    },
                    onPointerUp: (evt) {
                      _pos.remove(evt.pointer);
                      if (_pos.isNotEmpty) {
                        _peak = math.max(_peak, _pos.length + 1);
                        return;
                      }
                      _cancelHold();
                      final quick = DateTime.now()
                              .difference(_downAt)
                              .inMilliseconds <
                          _tapMs;
                      if (!_claimed && !_scrolled && _travel <= _slop && quick) {
                        final action = _actionForFingers(_peak);
                        if (action != null) _tapClick(action);
                      }
                      _resetGesture();
                    },
                    onPointerCancel: (evt) {
                      _pos.remove(evt.pointer);
                      if (_pos.isEmpty) {
                        _cancelHold();
                        _resetGesture();
                      }
                    },
                    child: Stack(
                      children: [
                        // 顶部状态点
                        Positioned(
                          left: 16,
                          top: 14,
                          child: Row(
                            children: [
                              Container(
                                width: 6,
                                height: 6,
                                decoration: BoxDecoration(
                                  color: hid.ready
                                      ? const Color(0xFF26B36B)
                                      : const Color(0xFF5E6675),
                                  shape: BoxShape.circle,
                                ),
                              ),
                              const SizedBox(width: 6),
                              Text(
                                !hid.enabled
                                    ? '触控板 · 已关闭'
                                    : hid.channel == 'bt'
                                        ? '触控板 · 蓝牙'
                                        : hid.channel == 'tcp'
                                            ? '触控板 · HID'
                                            : '触控板 · 未连接',
                                style: TextStyle(
                                  fontSize: 12,
                                  color: hid.ready
                                      ? const Color(0xFF6BE3A2)
                                      : const Color(0xFF6E7686),
                                ),
                              ),
                            ],
                          ),
                        ),
                        // 中心淡图标
                        const Center(
                          child: Icon(
                            Icons.touch_app_outlined,
                            size: 44,
                            color: Color(0xFF2C313A),
                          ),
                        ),
                      ],
                    ),
                  ),
                ),
                // 鼠标三键条（左/中/右）：在卡片内部，避开系统多指手势
                const Padding(
                  padding: EdgeInsets.fromLTRB(10, 0, 10, 10),
                  child: MouseButtonBar(),
                ),
              ],
            ),
          ),
        );
      },
    );
  }
}

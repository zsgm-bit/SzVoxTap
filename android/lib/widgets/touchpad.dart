import 'dart:async';
import 'dart:math' as math;

import 'package:flutter/services.dart';
import 'package:material_ui/material_ui.dart';

import '../services/app_settings.dart';
import '../services/air_mouse.dart';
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
  bool _airDown = false; // 本次按下落在飞鼠操控区（按下那一刻的模式）

  // 移动轨迹：24ms 节流采样，绿点 0.6s 渐隐缩小后自动移除
  final List<_Trail> _trails = <_Trail>[];
  int _trailSeq = 0;
  DateTime _lastTrailAt = DateTime.fromMillisecondsSinceEpoch(0);

  void _addTrail(Offset pos) {
    final now = DateTime.now();
    if (now.difference(_lastTrailAt).inMilliseconds < 24) return;
    _lastTrailAt = now;
    final id = ++_trailSeq;
    setState(() => _trails.add(_Trail(id: id, pos: pos)));
  }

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
      animation: Listenable.merge([hid, AirMouse.instance]),
      builder: (context, _) {
        // 飞鼠按住 = 整块触控板就是一颗大按钮：蓝色实底高亮 + 发光边框，
        // 松手立刻回常态，给足「按住了 / 松开了」的强反馈。
        final held = AirMouse.instance.armed;
        return AnimatedContainer(
          duration: const Duration(milliseconds: 100),
          decoration: BoxDecoration(
            color: held
                ? const Color(0xFF1C3A6E)
                : const Color(0xFF15171C),
            borderRadius: BorderRadius.circular(16),
            border: Border.all(
              color: held
                  ? const Color(0xFF7FA6FF)
                  : AirMouse.instance.active
                      ? const Color(0xFF2D6BFF).withValues(alpha: 0.4)
                      : hid.ready
                          ? const Color(0xFF26B36B).withValues(alpha: 0.4)
                          : const Color(0xFF2A2F3A),
              width: held || hid.ready || AirMouse.instance.active ? 2 : 1,
            ),
            boxShadow: held
                ? [const BoxShadow(color: Color(0x802D6BFF), blurRadius: 22)]
                : null,
          ),
          child: ClipRRect(
            borderRadius: BorderRadius.circular(16),
            // 三键条放在卡片内部底部：手指落在按钮上时不会再被触控板的
            // Listener 当成「拖动/点按」，否则一次点击会同时产生左键和拖拽。
            child: Column(
              children: [
                Expanded(
                  child: Listener(
                    behavior: HitTestBehavior.opaque,
                    onPointerDown: (evt) {
                      // 飞鼠开启 → 本区域是「飞鼠操控区」，与触控板手势互斥：
                      // 按住 = 指针移动（armed），松手 = 锁定。任何触控板手势
                      // （移动/滚轮/点按/长按）都不再触发，避免两种输入同时生效。
                      if (AirMouse.instance.active) {
                        if (_pos.isEmpty) {
                          _pos[evt.pointer] = evt.localPosition;
                          _airDown = true;
                          HapticFeedback.selectionClick();
                          AirMouse.instance.arm();
                        }
                        return;
                      }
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
                      // 飞鼠操控区：手指位置无意义（陀螺仪在采样），不产生触控板输出
                      if (AirMouse.instance.active || AirMouse.instance.armed || _airDown) {
                        return;
                      }
                      // 触控态滑动：记录绿色轨迹点（飞鼠/滚轮不画）
                      if (_pos.length == 1) _addTrail(evt.localPosition);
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
                      if (_airDown) {
                        AirMouse.instance.disarm();
                        _airDown = false;
                        _resetGesture();
                        return;
                      }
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
                      if (_airDown) {
                        AirMouse.instance.disarm();
                        _airDown = false;
                      }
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
                                  color: hid.enabled
                                      ? const Color(0xFF26B36B)
                                      : const Color(0xFF5E6675),
                                  shape: BoxShape.circle,
                                ),
                              ),
                              const SizedBox(width: 6),
                              RichText(
                                text: TextSpan(
                                  children: [
                                    TextSpan(
                                      text: AirMouse.instance.active ? '飞鼠' : '触控',
                                      style: TextStyle(
                                        fontSize: 12,
                                        fontWeight: FontWeight.w700,
                                        color: hid.enabled
                                            ? const Color(0xFF6BE3A2)
                                            : const Color(0xFF6E7686),
                                      ),
                                    ),
                                    TextSpan(
                                      text: AirMouse.instance.active
                                          ? (AirMouse.instance.armed
                                              ? ' · 操控中（松手锁定）'
                                              : ' · 按住移动')
                                          : !hid.enabled
                                              ? ' · 已关闭'
                                              : hid.channel == 'bt'
                                                  ? ' · 蓝牙'
                                                  : hid.channel == 'tcp'
                                                      ? ' · HID'
                                                      : ' · 未连接',
                                      style: const TextStyle(
                                        fontSize: 12,
                                        color: Color(0xFF8B94A3),
                                      ),
                                    ),
                                  ],
                                ),
                              ),
                            ],
                          ),
                        ),
                        // 原型触控卡右上角的绿色光标点：触控态常驻，
                        // 飞鼠态由 _CursorMap 接管真实光标位置。
                        if (!AirMouse.instance.active)
                          Positioned(
                            right: 72,
                            top: 48,
                            child: Container(
                              width: 6,
                              height: 6,
                              decoration: const BoxDecoration(
                                color: Color(0xFF26B36B),
                                shape: BoxShape.circle,
                              ),
                            ),
                          ),
                        // 中心淡图标：飞鼠模式换成操控提示
                        Center(
                          child: AirMouse.instance.active
                              ? Column(
                                  mainAxisSize: MainAxisSize.min,
                                  children: [
                                    Icon(
                                      Icons.air_rounded,
                                      size: 44,
                                      color: held
                                          ? Colors.white
                                          : const Color(0xFF2D6BFF)
                                              .withValues(alpha: 0.45),
                                    ),
                                    const SizedBox(height: 8),
                                    Text(
                                      '按住后晃动 / 倾斜手机\n移动光标，点按为点击',
                                      textAlign: TextAlign.center,
                                      style: TextStyle(
                                        fontSize: 13,
                                        height: 1.5,
                                        color: held
                                            ? Colors.white
                                            : const Color(0xFF2D6BFF)
                                                .withValues(alpha: 0.75),
                                      ),
                                    ),
                                  ],
                                )
                              : const Icon(
                                  Icons.touch_app_outlined,
                                  size: 44,
                                  color: Color(0xFF2C313A),
                                ),
                        ),
                        // 轨迹层：不参与命中测试，点按/拖拽照常落到 Listener
                        Positioned.fill(
                          child: IgnorePointer(
                            child: Stack(
                              children: [
                                for (final t in _trails)
                                  Positioned(
                                    key: ValueKey(t.id),
                                    left: t.pos.dx - 5,
                                    top: t.pos.dy - 5,
                                    child: TweenAnimationBuilder<double>(
                                      tween: Tween<double>(begin: 1, end: 0),
                                      duration: const Duration(milliseconds: 600),
                                      onEnd: () => setState(() => _trails
                                          .removeWhere((x) => x.id == t.id)),
                                      builder: (context, v, child) => Opacity(
                                        opacity: 0.8 * v,
                                        child: Transform.scale(
                                          scale: 1 - 0.6 * v,
                                          child: child,
                                        ),
                                      ),
                                      child: const SizedBox(
                                        width: 10,
                                        height: 10,
                                        child: DecoratedBox(
                                          decoration: BoxDecoration(
                                            color: Color(0xFF26B36B),
                                            shape: BoxShape.circle,
                                          ),
                                        ),
                                      ),
                                    ),
                                  ),
                              ],
                            ),
                          ),
                        ),
                      ],
                    ),
                  ),
                ),
                // 鼠标三键条：贴着卡片底边铺满，无内缩（原型一体成型）
                const MouseButtonBar(),
              ],
            ),
          ),
        );
      },
    );
  }
}

class _Trail {
  const _Trail({required this.id, required this.pos});

  final int id;
  final Offset pos;
}

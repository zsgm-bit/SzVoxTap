import 'dart:async';

import 'package:material_ui/material_ui.dart';

import '../services/air_mouse.dart';
import '../services/app_settings.dart';
import '../services/audio_service.dart';
import '../services/cursor_link.dart';
import '../services/haptic_service.dart';
import '../services/hid_service.dart';
import '../services/input_mode.dart';
import '../services/link_quality.dart';
import '../services/touchpad_gesture.dart';
import '../services/transport_service.dart';
import 'mouse_buttons.dart';

/// 触控板：
///
/// - 单指移动 → 光标；轻点 → 左键；双击后按住拖动 → 拖拽；
/// - 单指按住不动 → 长按动作（默认查词，可配置）；
/// - 双指滑动 → 横/竖滚动；捏合 → 缩放；旋转 → 旋转；轻点 → 右键；
/// - 三指上/下滑 → 音量 +/-；三指轻点 → 中键（可配置）；开启三指拖移时改为拖移；
/// - 四指左/右 → 切换桌面，下滑 → 显示桌面（各方向可自定义）；
/// - 五指轻点 → 语音开关；五指双击 → 语音常开；捏合/张开 → 启动台/显示桌面。
///
/// 手势识别集中在 [TouchpadGestureEngine]，本 Widget 只负责原始指针采集、
/// 飞鼠操控区互斥、视觉反馈和把语义动作交给 [HidService]。
class Touchpad extends StatefulWidget {
  const Touchpad({
    super.key,
    this.fullscreen = false,
    this.showPlatformToggle = true,
    this.showMouseButtons = true,
  });

  /// MAC 全屏触控板：铺满整屏、无卡片边框/标题行/三键条，反馈层顶到屏幕边缘。
  final bool fullscreen;

  /// 是否在触控板右上角显示 MAC / WIN 切换（全屏 MAC 下由胶囊负责，隐藏）。
  final bool showPlatformToggle;

  /// 是否在卡片底部显示鼠标三键条（MAC 全屏隐藏）。
  final bool showMouseButtons;

  @override
  State<Touchpad> createState() => _TouchpadState();
}

class _TouchpadState extends State<Touchpad> with WidgetsBindingObserver
    implements TouchpadGestureSink {
  late final TouchpadGestureEngine _engine;

  /// 飞鼠操控区当前按下的手指位置（pointer id → 本地坐标）。
  final Map<int, Offset> _pos = <int, Offset>{};

  bool _airDown = false; // 本次按下落在飞鼠操控区（按下那一刻的模式）
  bool _airArmed = false;
  bool _airSuppressed = false; // 本次按下被判定为双击的第二下
  DateTime? _airDownAt;
  DateTime? _lastAirUp; // 上一次「短按且无位移」的抬起时刻
  double _airTravel = 0;

  /// 超过这个按住时长或位移才真正进入操控态（毫秒 / 逻辑像素）
  static const _armDelayMs = 150;
  static const _armMovePx = 3.0;

  /// 双击回中的两次按下最大间隔（毫秒）
  static const _doubleGapMs = 300;

  /// 移动轨迹：24ms 节流采样，淡蓝点由大变小、渐隐后自动移除。
  /// 是否显示由设置页「显示轨迹」开关控制。
  final List<_Trail> _trails = <_Trail>[];
  int _trailSeq = 0;
  DateTime _lastTrailAt = DateTime.fromMillisecondsSinceEpoch(0);

  void _addTrail(Offset pos) {
    if (!AppSettings.instance.showTrail) return;
    final now = DateTime.now();
    if (now.difference(_lastTrailAt).inMilliseconds < 24) return;
    _lastTrailAt = now;
    final id = ++_trailSeq;
    setState(() => _trails.add(_Trail(id: id, pos: pos)));
  }

  void _onSettingsChanged() {
    if (!AppSettings.instance.showTrail && _trails.isNotEmpty) {
      setState(() => _trails.clear());
    }
  }

  /// 是否处于飞鼠模式：唯一真源是 InputModeController，不看 AirMouse.active。
  bool get _airMode =>
      InputModeController.instance.mode == InputMode.airmouse;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    AppSettings.instance.addListener(_onSettingsChanged);
    _engine = TouchpadGestureEngine(sink: this);
  }

  @override
  void dispose() {
    AppSettings.instance.removeListener(_onSettingsChanged);
    WidgetsBinding.instance.removeObserver(this);
    _engine.dispose();
    super.dispose();
  }

  /// 横竖屏翻转 / 窗口尺寸变化：取消未完成手势并释放可能按住的鼠标键，
  /// 避免旋转后残留拖拽左键或把旧触点坐标当成新画布上的移动。
  @override
  void didChangeMetrics() {
    super.didChangeMetrics();
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (mounted) _abortActiveInput();
    });
  }

  void _abortActiveInput() {
    _engine.cancelAll();
    _pos.clear();
    if (_airArmed) AirMouse.instance.disarm();
    _airDown = false;
    _airArmed = false;
    _airSuppressed = false;
    _airTravel = 0;
    _lastAirUp = null;
    if (_trails.isNotEmpty) {
      setState(() => _trails.clear());
    }
    // 防御性释放三个鼠标键：旋转瞬间若恰好按住某键，不让电脑端卡键。
    unawaited(HidService.instance.button('left', false));
    unawaited(HidService.instance.button('right', false));
    unawaited(HidService.instance.button('middle', false));
  }

  // ------------------------------------------------------------ 手势输出
  @override
  void moveBy(double dx, double dy) {
    if (!InputModeController.instance.canSendPointer(
        source: InputMode.touchpad)) {
      return;
    }
    unawaited(HidService.instance.move(dx, dy));
  }

  @override
  void scrollBy(double dx, double dy) {
    if (!InputModeController.instance.canSendPointer(
        source: InputMode.touchpad)) {
      return;
    }
    unawaited(HidService.instance.scroll(dx, dy));
  }

  @override
  void button(String name, bool down) {
    unawaited(HidService.instance.button(name, down));
  }

  @override
  void click(String action) {
    if (action == 'lookup') {
      gesture('lookup');
      return;
    }
    unawaited(HidService.instance.click(action));
  }

  @override
  void gesture(String action) {
    unawaited(HidService.instance.gesture(
      action,
      mode: AppSettings.instance.platformMode,
    ));
  }

  @override
  void haptic() {
    unawaited(HapticService.instance.feedback());
  }

  @override
  void voice(String action) {
    if (action == 'voice') {
      unawaited(AudioService.instance.toggleVoice());
    } else if (action == 'voice_always_on') {
      unawaited(AudioService.instance.toggleAlwaysOn());
    }
  }

  TouchpadGestureConfig _gestureConfig() {
    final s = AppSettings.instance;
    return TouchpadGestureConfig(
      twoFingerClick: s.twoFingerClick,
      threeFingerClick: s.threeFingerClick,
      longPressAction: s.longPressAction,
      longPressMs: s.longPressMs,
      scrollSpeed: s.scrollSpeed,
      multiFingerGestures: s.multiFingerGestures,
      threeFingerDrag: s.threeFingerDrag,
      pinchZoom: s.pinchZoom,
      rotateEnabled: s.rotateEnabled,
      edgeFilter: s.edgeFilter,
      palmRejection: s.palmRejection,
      pressureClick: s.pressureClick,
      fourFingerLeft: s.fourLeftAction,
      fourFingerRight: s.fourRightAction,
      fourFingerUp: s.fourUpAction,
      fourFingerDown: s.fourDownAction,
      fiveFingerTap: s.fiveTapAction,
      fiveFingerDoubleTap: s.fiveDoubleTapAction,
      fiveFingerPinch: s.fivePinchAction,
      fiveFingerSpread: s.fiveSpreadAction,
      macMode: s.platformMode == 'mac',
    );
  }

  @override
  Widget build(BuildContext context) {
    final hid = HidService.instance;
    return AnimatedBuilder(
      animation: Listenable.merge([
        hid,
        AirMouse.instance,
        AppSettings.instance,
        InputModeController.instance,
        TransportService.instance,
      ]),
      builder: (context, _) {
        // 触控区域不再做蓝色高亮反馈；长按移动的轨迹由「显示轨迹」开关控制。
        final fullscreen = widget.fullscreen;
        final held = AirMouse.instance.armed;
        final showTrail = AppSettings.instance.showTrail;
        final hintColor =
            held ? Colors.white : const Color(0xFF6E7686);
        final showMouseBar = widget.showMouseButtons && !fullscreen;
        final radius = fullscreen ? 0.0 : 16.0;
        return Container(
          decoration: fullscreen
              ? const BoxDecoration(color: Color(0xFF0D0F13))
              : BoxDecoration(
                  color: const Color(0xFF15171C),
                  borderRadius: BorderRadius.circular(radius),
                  border: Border.all(color: const Color(0xFF1D2129)),
                ),
          child: ClipRRect(
            borderRadius: BorderRadius.circular(radius),
            // 三键条放在卡片内部底部：手指落在按钮上时不会再被触控板的
            // Listener 当成「拖动/点按」，否则一次点击会同时产生左键和拖拽。
            child: Column(
              children: [
                Expanded(
                  child: LayoutBuilder(
                    builder: (context, constraints) {
                      _engine.setCanvas(constraints.biggest);
                      return Stack(
                        children: [
                          Positioned.fill(
                            child: Listener(
                              behavior: HitTestBehavior.opaque,
                              onPointerDown: (evt) {
                                // 飞鼠开启 → 本区域是「飞鼠操控区」，与触控板
                                // 手势互斥：按住 = 指针移动（armed），松手 = 锁定。
                                if (_airMode) {
                                  if (_pos.isEmpty) {
                                    final now = DateTime.now();
                                    _pos[evt.pointer] = evt.localPosition;
                                    _airDown = true;
                                    _airDownAt = now;
                                    _airTravel = 0;
                                    _airArmed = false;
                                    final lastUp = _lastAirUp;
                                    final gap = lastUp == null
                                        ? 1 << 30
                                        : now.difference(lastUp).inMilliseconds;
                                    _airSuppressed = lastUp != null &&
                                        gap <= _doubleGapMs;
                                    if (_airSuppressed) {
                                      _lastAirUp = null;
                                      unawaited(
                                          HapticService.instance.feedback());
                                      unawaited(
                                          CursorLink.instance.recenter());
                                    }
                                  }
                                  return;
                                }
                                _engine.config = _gestureConfig();
                                _engine.onDown(
                                  evt.pointer,
                                  evt.localPosition,
                                  pressure: evt.pressure,
                                  radius: evt.radiusMajor,
                                );
                              },
                              onPointerMove: (evt) {
                                if (_airMode || _airDown) {
                                  final prev = _pos[evt.pointer];
                                  if (prev == null) return;
                                  final d = evt.localPosition - prev;
                                  _pos[evt.pointer] = evt.localPosition;
                                  if (!_airDown || _airArmed || _airSuppressed) {
                                    return;
                                  }
                                  final downAt = _airDownAt;
                                  if (downAt == null) return;
                                  _airTravel += d.distance;
                                  final heldMs = DateTime.now()
                                      .difference(downAt)
                                      .inMilliseconds;
                                  if (heldMs > _armDelayMs ||
                                      _airTravel > _armMovePx) {
                                    _airArmed = true;
                                    unawaited(
                                        HapticService.instance.feedback());
                                    AirMouse.instance.arm();
                                  }
                                  return;
                                }
                                _engine.config = _gestureConfig();
                                final tracked = _engine.onMove(
                                  evt.pointer,
                                  evt.localPosition,
                                  pressure: evt.pressure,
                                );
                                if (tracked && _engine.activePointers == 1) {
                                  _addTrail(evt.localPosition);
                                }
                              },
                              onPointerUp: (evt) {
                                if (_airDown) {
                                  _pos.remove(evt.pointer);
                                  final wasShort = !_airArmed &&
                                      !_airSuppressed &&
                                      _airTravel <= _armMovePx;
                                  if (_airArmed) AirMouse.instance.disarm();
                                  if (wasShort) _lastAirUp = DateTime.now();
                                  _airDown = _airArmed = _airSuppressed = false;
                                  return;
                                }
                                if (_airMode) {
                                  _pos.remove(evt.pointer);
                                  return;
                                }
                                _engine.config = _gestureConfig();
                                _engine.onUp(evt.pointer);
                              },
                              onPointerCancel: (evt) {
                                if (_airDown) {
                                  _pos.remove(evt.pointer);
                                  if (_airArmed) AirMouse.instance.disarm();
                                  _airDown =
                                      _airArmed = _airSuppressed = false;
                                  return;
                                }
                                if (_airMode) {
                                  _pos.remove(evt.pointer);
                                  return;
                                }
                                _engine.onCancel(evt.pointer);
                              },
                              child: Stack(
                                children: [
                                  // 顶部状态文字（绿点已移除：状态由文字与边框表达）；
                                  // MAC 全屏触控板不显示标题行。
                                  if (!fullscreen)
                                    Positioned(
                                    left: 16,
                                    top: 14,
                                    child: Row(
                                      children: [
                                        RichText(
                                          text: TextSpan(
                                            children: [
                                              TextSpan(
                                                text: _airMode
                                                    ? '飞鼠'
                                                    : '触控',
                                                style: TextStyle(
                                                  fontSize: 12,
                                                  fontWeight: FontWeight.w700,
                                                  color: hid.enabled
                                                      ? const Color(0xFF6BE3A2)
                                                      : const Color(0xFF6E7686),
                                                ),
                                              ),
                                              TextSpan(
                                                text: _airMode
                                                    ? (AirMouse
                                                            .instance.armed
                                                        ? ' · 操控中（松手锁定）'
                                                        : ' · 按住移动')
                                                    : !hid.enabled
                                                        ? ' · 已关闭'
                                                        : (hid.channel == 'bt' ||
                                                                hid.channel == 'ble')
                                                            ? ' · 蓝牙'
                                                            : hid.channel ==
                                                                    'tcp'
                                                                ? ' · HID'
                                                                : ' · 未连接',
                                                style: TextStyle(
                                                  fontSize: 12,
                                                  color: held
                                                      ? Colors.white
                                                      : hintColor,
                                                ),
                                              ),
                                            ],
                                          ),
                                        ),
                                      ],
                                    ),
                                  ),
                                  // 中心淡图标：飞鼠模式换成操控提示；MAC 全屏隐藏以保持整屏干净
                                  Center(
                                    child: fullscreen && !_airMode
                                        ? const SizedBox.shrink()
                                        : _airMode
                                        ? Column(
                                            mainAxisSize: MainAxisSize.min,
                                            children: [
                                              Icon(
                                                Icons.air_rounded,
                                                size: 44,
                                                color: hintColor,
                                              ),
                                              const SizedBox(height: 8),
                                              Text(
                                                '按住后晃动 / 倾斜手机\n移动光标，点按为点击',
                                                textAlign: TextAlign.center,
                                                style: TextStyle(
                                                  fontSize: 13,
                                                  height: 1.5,
                                                  color: hintColor,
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
                                  // 轨迹层：不参与命中测试，由「显示轨迹」开关控制
                                  if (showTrail)
                                    Positioned.fill(
                                      child: IgnorePointer(
                                        child: Stack(
                                          children: [
                                            for (final t in _trails)
                                              Positioned(
                                                key: ValueKey(t.id),
                                                left: t.pos.dx - 6,
                                                top: t.pos.dy - 6,
                                                child: TweenAnimationBuilder<
                                                    double>(
                                                  tween: Tween<double>(
                                                      begin: 1, end: 0),
                                                  duration: const Duration(
                                                      milliseconds: 700),
                                                  onEnd: () => setState(() =>
                                                      _trails.removeWhere(
                                                          (x) => x.id == t.id)),
                                                  builder:
                                                      (context, v, child) =>
                                                          Opacity(
                                                    opacity: 0.8 * v,
                                                    child: Transform.scale(
                                                      scale: 0.35 + 0.65 * v,
                                                      child: child,
                                                    ),
                                                  ),
                                                  child: const SizedBox(
                                                    width: 12,
                                                    height: 12,
                                                    child: DecoratedBox(
                                                      decoration: BoxDecoration(
                                                        color:
                                                            Color(0xFF9DBBFF),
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
                          // MAC / WIN 模式切换：触控板右上角（MAC 全屏下由胶囊负责）
                          if (widget.showPlatformToggle && !fullscreen)
                            const Positioned(
                              right: 12,
                              top: 10,
                              child: _PlatformModeToggle(),
                            ),
                          // 弱网暂停：指针停发，按键/语音/文字仍可用。
                          if (InputModeController.instance.pointerPaused)
                            const Positioned(
                              left: 12,
                              right: 12,
                              bottom: 10,
                              child: _WeakNetworkBanner(),
                            )
                          // 轻/中度弱网软提示：指针仍可用，已自动降频合并+校验，
                          // 不做静默处理，让用户知道链路在波动。
                          else if (TransportService.instance.linkQuality ==
                              LinkQuality.weak)
                            const Positioned(
                              left: 12,
                              bottom: 10,
                              child: _WeakNetHint(),
                            ),
                        ],

                      );
                    },
                  ),
                ),
                // 鼠标三键条：贴着卡片底边铺满（MAC 全屏隐藏）
                if (showMouseBar) const MouseButtonBar(),
              ],
            ),
          ),
        );
      },
    );
  }
}

/// 轻/中度弱网软提示：只告知「已自动优化」，不禁用指针、不打断操作。
class _WeakNetHint extends StatelessWidget {
  const _WeakNetHint();

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 5),
      decoration: BoxDecoration(
        color: const Color(0xFF2A2410).withValues(alpha: 0.9),
        borderRadius: BorderRadius.circular(8),
        border: Border.all(color: const Color(0xFF6E5A1E)),
      ),
      child: const Row(
        mainAxisSize: MainAxisSize.min,
        children: [
          Icon(Icons.wifi_tethering, size: 13, color: Color(0xFFE0C24A)),
          SizedBox(width: 5),
          Text('网络波动 · 已自动优化触控',
              style: TextStyle(fontSize: 10.5, color: Color(0xFFE0C24A))),
        ],
      ),
    );
  }
}

/// 弱网 / 断链指针暂停横幅：显示暂停原因与恢复冷却，恢复按钮受 10s 冷却约束。
class _WeakNetworkBanner extends StatefulWidget {
  const _WeakNetworkBanner();

  @override
  State<_WeakNetworkBanner> createState() => _WeakNetworkBannerState();
}

class _WeakNetworkBannerState extends State<_WeakNetworkBanner> {
  Timer? _tick;

  @override
  void initState() {
    super.initState();
    _tick = Timer.periodic(const Duration(seconds: 1), (_) {
      if (mounted) setState(() {});
    });
  }

  @override
  void dispose() {
    _tick?.cancel();
    _tick = null;
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final controller = InputModeController.instance;
    return AnimatedBuilder(
      animation: controller,
      builder: (context, _) {
        if (!controller.pointerPaused) return const SizedBox.shrink();
        final remaining = controller.cooldownRemaining;
        final ready = remaining == Duration.zero;
        final reason = controller.weakReason;
        final prefix = (reason == null || reason == '弱网')
            ? '弱网'
            : '弱网（$reason）';
        return Container(
          padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 7),
          decoration: BoxDecoration(
            color: const Color(0xFF3A2310).withValues(alpha: 0.95),
            borderRadius: BorderRadius.circular(9),
            border: Border.all(color: const Color(0xFF8A5A18)),
          ),
          child: Row(
            children: [
              const Icon(Icons.wifi_off_rounded,
                  size: 14, color: Color(0xFFF0A020)),
              const SizedBox(width: 7),
              Expanded(
                child: Text(
                  '$prefix，已暂停触控/飞鼠，仅保留按键/语音/文字',
                  style: const TextStyle(fontSize: 11, color: Color(0xFFE8D1A8)),
                ),
              ),
              const SizedBox(width: 6),
              GestureDetector(
                onTap: ready ? () => controller.resumePointer() : null,
                child: Container(
                  padding:
                      const EdgeInsets.symmetric(horizontal: 10, vertical: 4),
                  decoration: BoxDecoration(
                    color: ready
                        ? const Color(0xFFF0A020).withValues(alpha: 0.22)
                        : const Color(0xFF2A2620),
                    borderRadius: BorderRadius.circular(7),
                    border: Border.all(
                      color: ready
                          ? const Color(0xFFF0A020)
                          : const Color(0xFF4A4034),
                    ),
                  ),
                  child: Text(
                    ready ? '恢复' : '冷却 ${remaining.inSeconds + 1}s',
                    style: TextStyle(
                      fontSize: 11,
                      fontWeight: FontWeight.w700,
                      color: ready
                          ? const Color(0xFFF7D79A)
                          : const Color(0xFF8B8072),
                    ),
                  ),
                ),
              ),
            ],
          ),
        );
      },
    );
  }
}

class _PlatformModeToggle extends StatelessWidget {
  const _PlatformModeToggle();

  void _select(AppSettings settings, String mode) {
    if (settings.platformMode == mode) return;
    unawaited(settings.setPlatformMode(mode));
    unawaited(TransportService.instance.syncPlatformMode());
    unawaited(HapticService.instance.feedback());
  }

  @override
  Widget build(BuildContext context) {
    final settings = AppSettings.instance;
    return AnimatedBuilder(
      animation: settings,
      builder: (context, _) {
        final mac = settings.platformMode == 'mac';
        return Container(
          padding: const EdgeInsets.all(2),
          decoration: BoxDecoration(
            color: const Color(0xFF1C2028),
            borderRadius: BorderRadius.circular(9),
            border: Border.all(color: const Color(0xFF2A2F3A)),
          ),
          child: Row(
            mainAxisSize: MainAxisSize.min,
            children: [
              _chip('MAC', mac, () => _select(settings, 'mac')),
              _chip('WIN', !mac, () => _select(settings, 'win')),
            ],
          ),
        );
      },
    );
  }

  Widget _chip(String label, bool selected, VoidCallback onTap) {
    return GestureDetector(
      behavior: HitTestBehavior.opaque,
      onTap: onTap,
      child: Container(
        padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 4),
        decoration: BoxDecoration(
          color: selected
              ? const Color(0xFF26B36B).withValues(alpha: 0.18)
              : Colors.transparent,
          borderRadius: BorderRadius.circular(7),
        ),
        child: Text(
          label,
          style: TextStyle(
            fontSize: 10.5,
            fontWeight: FontWeight.w700,
            letterSpacing: 0.4,
            color: selected
                ? const Color(0xFF6BE3A2)
                : const Color(0xFF8B94A3),
          ),
        ),
      ),
    );
  }
}

class _Trail {
  const _Trail({required this.id, required this.pos});

  final int id;
  final Offset pos;
}

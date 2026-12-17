import 'dart:async';
import 'dart:math' as math;

import 'package:flutter/services.dart';
import 'package:material_ui/material_ui.dart';

import '../services/air_mouse.dart';
import '../services/app_config.dart';
import '../services/app_settings.dart';
import '../services/audio_service.dart';
import '../services/ble_service.dart';
import '../services/cursor_link.dart';
import '../services/hid_service.dart';
import '../services/input_mode.dart';
import '../services/screen_mode.dart';
import '../widgets/chat_input_bar.dart';
import '../widgets/control_cluster.dart';
import '../widgets/debug_hud.dart';
import '../widgets/touchpad.dart';
import '../services/transport_service.dart';
import 'settings_page.dart';

/// 一屏三区（可拖动分割）：触控板 / 方向键区 / 输入栏
class PadPage extends StatefulWidget {
  const PadPage({super.key});

  @override
  State<PadPage> createState() => _PadPageState();
}

class _PadPageState extends State<PadPage> {
  /// 触控板所占弹性比例（拖动分割线可调）
  int _topFlex = 120;

  @override
  void initState() {
    super.initState();
    // 默认 WIN 竖屏布局；用户手动选择 MAC 后进入整屏横屏触控板。
    ScreenMode.attach();
    ScreenMode.setPadVisible(true);
    _bootstrap();
  }

  TransportService? _transport;
  Timer? _baseTimer;
  bool _ensuring = false;
  DateTime _lastEnsure = DateTime.fromMillisecondsSinceEpoch(0);

  Future<void> _bootstrap() async {
    // HID 与 BLE 语音是基础服务：不管用户当前选择蓝牙、网络还是线缆，
    // 都常驻自动注册与广播，由原生看门狗与周期保活持续维持。
    _transport = TransportService.instance;
    TransportService.instance.addListener(_syncBaseServices);
    // 仅首次进入主页时允许申请一次权限；后续定时/状态触发的保活全部静默，
    // 绝不从后台再弹权限框（否则会与扫码页的相机权限请求冲突）。
    await _ensureBaseServices(force: true, silent: false);
    _baseTimer = Timer.periodic(const Duration(seconds: 4), (_) {
      if (!mounted) return;
      final hid = HidService.instance;
      final ble = BleService.instance;
      final hidMissing = hid.enabled && !hid.registered;
      final bleMissing = ble.state != BleState.advertising &&
          ble.state != BleState.connected;
      if (hidMissing || bleMissing) {
        unawaited(_ensureBaseServices());
      }
    });
  }

  Future<void> _syncBaseServices() async {
    final hid = HidService.instance;
    final ble = BleService.instance;
    if ((hid.enabled && !hid.registered) ||
        ble.state == BleState.idle ||
        ble.state == BleState.error) {
      await _ensureBaseServices();
    }
  }

  Future<void> _ensureBaseServices({bool force = false, bool silent = true}) async {
    if (_ensuring) return;
    final now = DateTime.now();
    if (!force && now.difference(_lastEnsure).inMilliseconds < 1200) return;
    _lastEnsure = now;
    _ensuring = true;
    try {
      final hid = HidService.instance;
      var hidRequested = false;
      if (hid.enabled && !hid.registered) {
        hidRequested = true;
        try {
          await hid.register(silent: silent);
          debugPrint('✅ hid.register OK');
        } catch (e) {
          debugPrint('❌ hid.register FAILED: $e');
        }
      }
      final ble = BleService.instance;
      if (ble.state == BleState.idle || ble.state == BleState.error) {
        try {
          // HID 与 BLE 申请同一组蓝牙权限：HID 已发起过申请时 BLE 必须静默，
          // 避免被拒后立刻二次弹框；仅 HID 关闭的首次启动由 BLE 申请一次。
          final bleSilent = silent || hidRequested;
          await ble.startAdvertising(silent: bleSilent);
          debugPrint('✅ ble.start OK');
        } catch (e) {
          debugPrint('❌ ble.start FAILED: $e');
        }
      }
    } finally {
      _ensuring = false;
    }
  }

  @override
  void dispose() {
    ScreenMode.setPadVisible(false);
    _baseTimer?.cancel();
    _baseTimer = null;
    _transport?.removeListener(_syncBaseServices);
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final settings = AppSettings.instance;
    return AnimatedBuilder(
      animation: settings,
      builder: (context, _) {
        if (settings.platformMode == 'mac') {
          return const _MacFullPad();
        }
        return _buildWinScaffold(context);
      },
    );
  }

  /// WIN 模式：保留原竖屏布局（顶栏 / 触控板 / 方向键区 / 输入栏 / 底栏 / 三键条）。
  Widget _buildWinScaffold(BuildContext context) {
    final settings = AppSettings.instance;
    return Scaffold(
      backgroundColor: const Color(0xFF0D0F13),
      appBar: AppBar(
        backgroundColor: const Color(0xFF0D0F13),
        elevation: 0,
        titleSpacing: 12,
        title: const _LogoText(),
        actions: [
          // HID 开关（默认开）
          const _ModeToggle(),
          const _AirMouseToggle(),
          IconButton(
            tooltip: '设置',
            icon: const Icon(Icons.settings_outlined),
            onPressed: () => Navigator.of(context).push(
              MaterialPageRoute(builder: (_) => const SettingsPage()),
            ),
          ),
        ],
      ),
      body: SafeArea(
        child: Padding(
          padding: const EdgeInsets.fromLTRB(14, 4, 14, 10),
          child: Column(
            children: [
              // 触控板（高度可用下方拖动手柄调节）
              Expanded(
                flex: _topFlex,
                child: Stack(
                  children: const [
                    Positioned.fill(child: Touchpad()),
                    // 光标预览窗落在操控区内部（标题行以下）。
                    Positioned(right: 10, top: 44, child: _CursorMap()),
                    Positioned(left: 10, top: 10, child: _AirHint()),
                  ],
                ),
              ),
              const SizedBox(height: 6),
              _SplitHandle(
                onDrag: (dy) => setState(() {
                  _topFlex = (_topFlex + dy * 2).round().clamp(20, 460);
                }),
              ),
              const ControlCluster(),
              // 按键区与底部输入栏的间距：原 10 → 40（增加 3 倍）
              const SizedBox(height: 40),
              const ChatInputBar(),
              const SizedBox(height: 6),
              // 底栏（原型顺序）：未连接胶囊 | HID | 模式 3 · ...
              Row(
                mainAxisAlignment: MainAxisAlignment.center,
                children: [
                  const _StatusChips(),
                  SizedBox(width: 8),
                  const _HidChip(),
                  const SizedBox(width: 8),
                  Flexible(child: _ModeHint()),
                ],
              ),
              if (settings.debugMode && AppConfig.showDebug) ...[
                const SizedBox(height: 6),
                const DebugHud(),
              ],
            ],
          ),
        ),
      ),
    );
  }
}

/// MAC 模式全屏触控板：
///
/// 隐藏 AppBar / 方向键区 / 输入栏 / 底栏 / 三键条，整屏都是触控板；
/// 左右边各保留 3 个可配置侧键（在设置中开关与自定义），右上角为
/// 「切换 WIN / 设置」小胶囊（可在设置中控制显示与透明度）。
class _MacFullPad extends StatelessWidget {
  const _MacFullPad();

  @override
  Widget build(BuildContext context) {
    final settings = AppSettings.instance;
    final pad = MediaQuery.of(context).padding;
    return Scaffold(
      backgroundColor: const Color(0xFF0D0F13),
      body: Stack(
        children: [
          const Positioned.fill(
            child: Touchpad(
              fullscreen: true,
              showPlatformToggle: false,
              showMouseButtons: false,
            ),
          ),
          // 飞鼠光标预览 / 提示：不拦截触控板触摸
          Positioned(
            left: pad.left + 12,
            top: pad.top + 12,
            child: const IgnorePointer(
              child: Column(
                mainAxisSize: MainAxisSize.min,
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  _CursorMap(),
                  SizedBox(height: 8),
                  _AirHint(),
                ],
              ),
            ),
          ),
          // 左侧 3 个快捷键
          Positioned(
            left: pad.left + 8,
            top: pad.top + 8,
            bottom: pad.bottom + 8,
            child: Center(
              child: _MacSideColumn(slots: settings.leftSideKeys),
            ),
          ),
          // 右侧 3 个快捷键
          Positioned(
            right: pad.right + 8,
            top: pad.top + 8,
            bottom: pad.bottom + 8,
            child: Center(
              child: _MacSideColumn(slots: settings.rightSideKeys),
            ),
          ),
          // 右上角小型「切换 WIN / 设置」胶囊
          if (settings.macCapsuleVisible)
            Positioned(
              right: pad.right + 12,
              top: pad.top + 10,
              child: _MacCapsule(opacity: settings.macCapsuleOpacity),
            ),
          // Debug 模式浮层：不拦截触控板触摸
          if (settings.debugMode && AppConfig.showDebug)
            Positioned(
              left: pad.left + 80,
              right: pad.right + 80,
              bottom: pad.bottom + 8,
              child: const IgnorePointer(
                child: Opacity(opacity: 0.8, child: DebugHud()),
              ),
            ),
        ],
      ),
    );
  }
}

/// MAC 全屏右上角胶囊：切换 WIN / 打开设置
class _MacCapsule extends StatelessWidget {
  const _MacCapsule({required this.opacity});

  final double opacity;

  void _toWin() {
    final s = AppSettings.instance;
    if (s.platformMode == 'win') return;
    HapticFeedback.selectionClick();
    unawaited(s.setPlatformMode('win'));
    unawaited(TransportService.instance.syncPlatformMode());
  }

  void _openSettings(BuildContext context) {
    HapticFeedback.selectionClick();
    Navigator.of(context).push(
      MaterialPageRoute(builder: (_) => const SettingsPage()),
    );
  }

  @override
  Widget build(BuildContext context) {
    return Opacity(
      opacity: opacity.clamp(0.15, 1.0),
      child: Container(
        height: 34,
        padding: const EdgeInsets.symmetric(horizontal: 4),
        decoration: BoxDecoration(
          color: const Color(0xFF151922).withValues(alpha: 0.9),
          borderRadius: BorderRadius.circular(17),
          border: Border.all(color: const Color(0xFF2A2F3A)),
        ),
        child: Row(
          mainAxisSize: MainAxisSize.min,
          children: [
            _CapsuleItem(
              label: '切换 WIN',
              icon: Icons.desktop_windows_outlined,
              onTap: _toWin,
            ),
            Container(width: 1, height: 15, color: const Color(0xFF2A2F3A)),
            _CapsuleItem(
              label: '设置',
              icon: Icons.settings_outlined,
              onTap: () => _openSettings(context),
            ),
          ],
        ),
      ),
    );
  }
}

class _CapsuleItem extends StatelessWidget {
  const _CapsuleItem({
    required this.label,
    required this.icon,
    required this.onTap,
  });

  final String label;
  final IconData icon;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    return GestureDetector(
      behavior: HitTestBehavior.opaque,
      onTap: onTap,
      child: Padding(
        padding: const EdgeInsets.symmetric(horizontal: 9, vertical: 6),
        child: Row(
          mainAxisSize: MainAxisSize.min,
          children: [
            Icon(icon, size: 13, color: const Color(0xFF9DBBFF)),
            const SizedBox(width: 4),
            Text(
              label,
              style: const TextStyle(
                fontSize: 11,
                fontWeight: FontWeight.w700,
                color: Color(0xFFD5DBE5),
              ),
            ),
          ],
        ),
      ),
    );
  }
}

/// MAC 全屏左/右侧键列：只显示启用中的槽位（最多 3 个）
class _MacSideColumn extends StatelessWidget {
  const _MacSideColumn({required this.slots});

  final List<SideKeySlot> slots;

  @override
  Widget build(BuildContext context) {
    final children = <Widget>[];
    for (final slot in slots) {
      if (!slot.enabled) continue;
      if (children.isNotEmpty) children.add(const SizedBox(height: 10));
      children.add(_MacSideKey(slot: slot));
    }
    if (children.isEmpty) return const SizedBox.shrink();
    return Column(mainAxisSize: MainAxisSize.min, children: children);
  }
}

/// MAC 全屏侧键：触摸按下高亮，抬手发送宏（与主界面 SmartKey 类似的单次触发）
class _MacSideKey extends StatefulWidget {
  const _MacSideKey({required this.slot});

  final SideKeySlot slot;

  @override
  State<_MacSideKey> createState() => _MacSideKeyState();
}

class _MacSideKeyState extends State<_MacSideKey> with WidgetsBindingObserver {
  bool _down = false;
  int? _pointer;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    super.dispose();
  }

  /// 旋转屏幕 / 尺寸变化：取消本次按压，不误发按键。
  @override
  void didChangeMetrics() {
    super.didChangeMetrics();
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (!mounted) return;
      if (_down) setState(() => _down = false);
      _pointer = null;
    });
  }

  void _press(int pointer) {
    if (_down) return;
    HapticFeedback.selectionClick();
    setState(() {
      _down = true;
      _pointer = pointer;
    });
  }

  void _release(int pointer, {required bool fire}) {
    if (!_down || _pointer != pointer) return;
    if (mounted) setState(() => _down = false);
    _pointer = null;
    if (fire) {
      HapticFeedback.lightImpact();
      unawaited(HidService.instance.macroKey(widget.slot.action));
    }
  }

  @override
  Widget build(BuildContext context) {
    return AnimatedBuilder(
      animation: AppSettings.instance,
      builder: (context, _) {
        final key = widget.slot.action;
        final custom = AppSettings.instance.keyLabels[key];
        final label = (custom != null && custom.isNotEmpty)
            ? custom
            : AppSettings.sideKeyLabel(key);
        final fontSize = label.length >= 4 ? 11.0 : 12.5;
        return Listener(
          behavior: HitTestBehavior.opaque,
          onPointerDown: (e) => _press(e.pointer),
          onPointerUp: (e) => _release(e.pointer, fire: true),
          onPointerCancel: (e) => _release(e.pointer, fire: false),
          child: AnimatedContainer(
            duration: const Duration(milliseconds: 90),
            width: 72,
            height: 52,
            decoration: BoxDecoration(
              color: _down
                  ? const Color(0xFF2D6BFF).withValues(alpha: 0.42)
                  : const Color(0xFF151922).withValues(alpha: 0.72),
              borderRadius: BorderRadius.circular(13),
              border: Border.all(
                color: _down ? const Color(0xFF7FA6FF) : const Color(0xFF2A2F3A),
                width: _down ? 1.5 : 1,
              ),
            ),
            child: Center(
              child: Padding(
                padding: const EdgeInsets.symmetric(horizontal: 5),
                child: FittedBox(
                  fit: BoxFit.scaleDown,
                  child: Text(
                    label,
                    maxLines: 1,
                    style: TextStyle(
                      fontSize: fontSize,
                      fontWeight: FontWeight.w700,
                      color: _down ? Colors.white : const Color(0xFFC6CEDA),
                    ),
                  ),
                ),
              ),
            ),
          ),
        );
      },
    );
  }
}

/// 顶栏品牌字：恢复默认文字色（原型 .brand = --ink）
class _LogoText extends StatelessWidget {
  const _LogoText();

  @override
  Widget build(BuildContext context) {
    return const Text(
      'szVoxTap',
      maxLines: 1,
      softWrap: false,
      overflow: TextOverflow.fade,
      style: TextStyle(
        fontSize: 17,
        fontWeight: FontWeight.w700,
        letterSpacing: -0.02,
        color: Color(0xFFE4E9F2),
      ),
    );
  }
}

/// 可拖动分割线：上下拖动改变触控板与控制区的高度比例
class _SplitHandle extends StatelessWidget {
  const _SplitHandle({required this.onDrag});

  final void Function(double dy) onDrag;

  @override
  Widget build(BuildContext context) {
    return GestureDetector(
      behavior: HitTestBehavior.opaque,
      onVerticalDragUpdate: (d) => onDrag(d.delta.dy),
      child: SizedBox(
        height: 22,
        child: Center(
          child: Container(
            width: 46,
            height: 4,
            decoration: BoxDecoration(
              color: const Color(0xFF2C323D),
              borderRadius: BorderRadius.circular(2),
            ),
          ),
        ),
      ),
    );
  }
}

class _ModeToggle extends StatelessWidget {
  const _ModeToggle();

  @override
  Widget build(BuildContext context) {
    final air = AirMouse.instance;
    final hid = HidService.instance;
    return AnimatedBuilder(
      animation: Listenable.merge([air, hid]),
      builder: (context, _) {
        // 原型顶栏是「模式切换」：触控 / 飞鼠，而不是 HID 开关。
        // 点一下回到触控（关飞鼠）；长按才切 HID 总开关，避免占一个胶囊。
        final on = InputModeController.instance.mode != InputMode.airmouse;
        final color = on
            ? const Color(0xFF26B36B)
            : const Color(0xFF6E7686);
        final label = hid.enabled ? '触控' : '触控关';
        return GestureDetector(
          onTap: () {
            InputModeController.instance.select(InputMode.touchpad);
          },
          onLongPress: () => hid.setEnabled(!hid.enabled),
          child: Container(
            margin: const EdgeInsets.only(right: 2),
            padding: const EdgeInsets.symmetric(horizontal: 11, vertical: 4),
            decoration: BoxDecoration(
              color: on
                  ? const Color(0xFF26B36B).withValues(alpha: 0.12)
                  : const Color(0xFF171B22),
              borderRadius: BorderRadius.circular(14),
              border: Border.all(color: on ? color : const Color(0xFF2A2F3A)),
            ),
            child: Text(
              label,
              style: TextStyle(fontSize: 11, fontWeight: FontWeight.w600, color: color),
            ),
          ),
        );
      },
    );
  }
}

class _StatusChips extends StatelessWidget {
  const _StatusChips();

  @override
  Widget build(BuildContext context) {
    final ble = BleService.instance;
    final hid = HidService.instance;
    final tcp = TransportService.instance;
    return AnimatedBuilder(
      animation: Listenable.merge([ble, hid, tcp]),
      builder: (context, _) {
        final error = tcp.tcpError;
        final anyConnected = hid.ready || ble.connected || tcp.tcpConnected;
        final color = error != null
            ? const Color(0xFFE85D5D)
            : (anyConnected ? const Color(0xFF26B36B) : const Color(0xFF6E7686));
        final label = error != null
            ? '配对失败'
            : !anyConnected
                ? '未连接'
                : tcp.tcpConnected
                    ? (tcp.tcpMode ?? 'TCP 已连')
                    : (hid.channel == 'bt' ? 'HID 已连' : '已连接');
        final detail = error ??
            'BLE=${ble.connected} · HID=${hid.channel} · TCP=${tcp.tcpConnected}'
                '${tcp.tcpAddress == null ? '' : ' (${tcp.tcpAddress})'}';
        return Row(
          children: [
            Tooltip(
              message: detail,
              child: Container(
                padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 5),
                decoration: BoxDecoration(
                  color: anyConnected || error != null
                      ? color.withValues(alpha: 0.18)
                      : const Color(0xFF171B22),
                  borderRadius: BorderRadius.circular(20),
                ),
                child: Row(
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    Icon(Icons.computer, size: 12, color: color),
                    const SizedBox(width: 5),
                    Text(
                      label,
                      style: TextStyle(
                        fontSize: 11,
                        fontWeight: FontWeight.w700,
                        color: color,
                      ),
                    ),
                  ],
                ),
              ),
            ),
          ],
        );
      },
    );
  }
}

/// 飞鼠开关：点亮后手机倾斜即可移动电脑光标
class _AirMouseToggle extends StatelessWidget {
  const _AirMouseToggle();

  @override
  Widget build(BuildContext context) {
    final air = AirMouse.instance;
    final hid = HidService.instance;
    return AnimatedBuilder(
      animation: Listenable.merge([air, hid]),
      builder: (context, _) {
        // 链路断了飞鼠就是死的（TransportService 会主动 stop），
        // 这里再兜一层：没有输入通道时不让胶囊保持高亮。
        final linked = hid.channel != 'none';
        final on =
            InputModeController.instance.mode == InputMode.airmouse && linked;
        return GestureDetector(
          onTap: InputModeController.instance.toggleAirMouse,
          // 长按 = 一键回中（光标卡在边上 / 找不到时的兜底）。
          // 注意：这里不能再套 Tooltip——它默认 triggerMode=longPress，内部
          // LongPressGestureRecognizer 会先进手势竞技场并胜出，长按只弹气泡，
          // recenter 永远不触发（真机踩过）。
          onLongPress: () => CursorLink.instance.recenter(),
          child: Container(
            margin: const EdgeInsets.symmetric(horizontal: 2),
            padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 5),
            decoration: BoxDecoration(
              color: on
                  ? const Color(0xFF2D6BFF).withValues(alpha: 0.20)
                  : const Color(0xFF171B22),
              borderRadius: BorderRadius.circular(20),
              border: Border.all(
                color: on ? const Color(0xFF2D6BFF) : const Color(0xFF2A2F3A),
              ),
            ),
            child: Row(
              mainAxisSize: MainAxisSize.min,
              children: [
                Text(
                  '飞鼠',
                  style: TextStyle(
                    fontSize: 11,
                    fontWeight: FontWeight.w700,
                    color: on
                        ? const Color(0xFF7FA6FF)
                        : const Color(0xFF6E7686),
                  ),
                ),
              ],
            ),
          ),
        );
      },
    );
  }
}

/// 飞鼠开启时在触控板右上角显示电脑光标的位置（USB / Wi-Fi 通道）。
///
/// 纯蓝牙 HID 拿不到光标坐标，这时退回原来的方向箭头——至少还能看出飞鼠开着。
class _CursorMap extends StatelessWidget {
  const _CursorMap();

  static const _w = 76.0;
  static const _h = 46.0;
  static const _dot = 8.0;

  @override
  Widget build(BuildContext context) {
    final air = AirMouse.instance;
    final link = CursorLink.instance;
    final st = AppSettings.instance;
    return AnimatedBuilder(
      animation: Listenable.merge([air, link, st]),
      builder: (context, _) {
        if (InputModeController.instance.mode != InputMode.airmouse) {
          return const SizedBox.shrink();
        }
        if (!link.live) {
          return Transform.rotate(
            angle: -math.pi / 4,
            child: Icon(
              Icons.navigation_rounded,
              size: st.airArrowSize,
              color: Color(st.airArrowColor),
            ),
          );
        }
        final edge = link.atEdge;
        final tint = edge ? const Color(0xFFF0A020) : const Color(0xFF2A2F3A);
        final dotColor = Color(st.airArrowColor);
        return Container(
          width: _w,
          height: _h,
          decoration: BoxDecoration(
            // 按住时融进蓝色操控区，避免深色方块压在蓝底上显得突兀
            color: air.armed
                ? const Color(0xFF16305C).withValues(alpha: 0.92)
                : const Color(0xFF0B0D11).withValues(alpha: 0.78),
            borderRadius: BorderRadius.circular(9),
            border: Border.all(color: tint, width: edge ? 1.4 : 1),
          ),
          child: Stack(
            children: [
              // 中心十字，方便判断「光标是不是在屏幕中央」
              Center(
                child: Container(
                  width: 12,
                  height: 1,
                  color: const Color(0xFF2A2F3A),
                ),
              ),
              Center(
                child: Container(
                  width: 1,
                  height: 10,
                  color: const Color(0xFF2A2F3A),
                ),
              ),
              Positioned(
                left: (link.nx * (_w - _dot)).clamp(0.0, _w - _dot),
                top: (link.ny * (_h - _dot)).clamp(0.0, _h - _dot),
                child: Container(
                  width: _dot,
                  height: _dot,
                  decoration: BoxDecoration(
                    color: dotColor,
                    shape: BoxShape.circle,
                    boxShadow: [
                      BoxShadow(
                        color: dotColor.withValues(alpha: 0.55),
                        blurRadius: 6,
                      ),
                    ],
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

/// 飞鼠状态提示（卡边 / 回中结果），2 秒后自动消失
class _AirHint extends StatelessWidget {
  const _AirHint();

  @override
  Widget build(BuildContext context) {
    final link = CursorLink.instance;
    return AnimatedBuilder(
      animation: link,
      builder: (context, _) {
        final text = link.hint;
        if (text == null ||
            InputModeController.instance.mode != InputMode.airmouse) {
          return const SizedBox.shrink();
        }
        return Container(
          padding: const EdgeInsets.symmetric(horizontal: 9, vertical: 5),
          decoration: BoxDecoration(
            color: const Color(0xFF1A1206).withValues(alpha: 0.9),
            borderRadius: BorderRadius.circular(8),
            border: Border.all(color: const Color(0xFF6B4A12)),
          ),
          child: Row(
            mainAxisSize: MainAxisSize.min,
            children: [
              const Icon(Icons.info_outline_rounded,
                  size: 12, color: Color(0xFFF0A020)),
              const SizedBox(width: 5),
              Text(
                text,
                style: const TextStyle(fontSize: 11, color: Color(0xFFE8C88A)),
              ),
            ],
          ),
        );
      },
    );
  }
}

/// 底栏 HID 标签：原型里它是独立一段，不参与连接状态胶囊。
class _HidChip extends StatelessWidget {
  const _HidChip();

  @override
  Widget build(BuildContext context) {
    final hid = HidService.instance;
    return AnimatedBuilder(
      animation: hid,
      builder: (context, _) {
        final on = hid.enabled;
        return Text(
          'HID',
          style: TextStyle(
            fontSize: 11,
            fontWeight: FontWeight.w600,
            color: on ? const Color(0xFF8B94A3) : const Color(0xFF5E6675),
          ),
        );
      },
    );
  }
}

class _ModeHint extends StatelessWidget {
  @override
  Widget build(BuildContext context) {
    final audio = AudioService.instance;
    final tcp = TransportService.instance;
    return AnimatedBuilder(
      animation: Listenable.merge([audio, tcp]),
      builder: (context, _) {
        // 帧长是编码参数（Opus 20ms），延迟是实测的端到端时延：
        // 采集一帧 + 半程网络 RTT（ping/pong 测出来）+ 电脑端解码注入约 2ms。
        final lat = tcp.latencyMs;
        final latText = lat == null ? '延迟 --' : '延迟 $lat ms';
        return Text(
          '模式 3 · 音频流直传 · 20ms · $latText',
          maxLines: 1,
          overflow: TextOverflow.ellipsis,
          style: const TextStyle(fontSize: 11, color: Color(0xFF5E6675)),
        );
      },
    );
  }
}

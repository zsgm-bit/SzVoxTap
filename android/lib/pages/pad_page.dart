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
import '../services/lan_discovery.dart';
import '../services/link_quality.dart';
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
  int _lastDisconnectSeq = 0;

  @override
  void initState() {
    super.initState();
    // 默认 WIN 竖屏布局；用户手动选择 MAC 后进入整屏横屏触控板。
    ScreenMode.attach();
    ScreenMode.setPadVisible(true);
    _lastDisconnectSeq = TransportService.instance.disconnectEventSeq;
    TransportService.instance.addListener(_onTransportChanged);
    _bootstrap();
  }

  void _onTransportChanged() {
    final tcp = TransportService.instance;
    final seq = tcp.disconnectEventSeq;
    if (seq == _lastDisconnectSeq) return;
    _lastDisconnectSeq = seq;
    if (!mounted) return;
    final msg = '${tcp.disconnectReason ?? '与电脑连接已断开'}，正在重连…';
    ScaffoldMessenger.of(context)
      ..hideCurrentSnackBar()
      ..showSnackBar(
        SnackBar(
          content: Text(msg),
          backgroundColor: const Color(0xFFE85D5D),
          duration: const Duration(seconds: 3),
        ),
      );
  }

  /// 手动刷新重连：刷新局域网发现 + 立即重建 TCP 连接。
  Future<void> _manualRefresh() async {
    unawaited(LanDiscoveryService.instance.rescan());
    await TransportService.instance.manualRefreshReconnect();
    if (!mounted) return;
    ScaffoldMessenger.of(context).showSnackBar(
      const SnackBar(
        content: Text('已刷新并重连'),
        backgroundColor: Color(0xFF00B578),
        duration: Duration(seconds: 2),
      ),
    );
  }

  Future<void> _bootstrap() async {
    // 硬规则（写死）：启动阶段不做任何蓝牙活动——不注册 HID、不启动 BLE 广播、
    // 不挂任何周期性“补启动/重试”定时器。蓝牙只能由用户在设置页显式点击
    // 「蓝牙 BLE」后单次开启（BLE 广播最多 60 秒，断开/超时即停，不自动重播）。
  }

  @override
  void dispose() {
    TransportService.instance.removeListener(_onTransportChanged);
    ScreenMode.setPadVisible(false);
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
          // 触控 / 触控关（点按回到触控板，长按切 HID 总开关）
          const _ModeToggle(),
          // 飞鼠开关（MAC 模式禁用飞鼠，不显示入口）
          if (InputModeController.airMouseAllowed) const _AirMouseToggle(),
          IconButton(
            tooltip: '刷新重连',
            icon: const Icon(Icons.refresh_rounded),
            onPressed: _manualRefresh,
          ),
          IconButton(
            tooltip: '设置',
            icon: const Icon(Icons.settings_outlined),
            onPressed: () => Navigator.of(context)
                .push(MaterialPageRoute(builder: (_) => const SettingsPage())),
          ),
        ],
      ),
      body: SafeArea(
        child: Padding(
          // 左右留白 6（原 14）：把宽度让给按键区，整体放大约 6%~10%
          padding: const EdgeInsets.fromLTRB(6, 4, 6, 0),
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
                  ],
                ),
              ),
              // 触控板与按键区间距固定 40（拖动手柄居中放在这段间距内）。
              const SizedBox(height: 9),
              _SplitHandle(
                onDrag: (dy) => setState(() {
                  _topFlex = (_topFlex + dy * 2).round().clamp(20, 460);
                }),
              ),
              const SizedBox(height: 9),
              // 按键区与输入栏的间距固定 20
              const ControlCluster(),
              const SizedBox(height: 20),
              const ChatInputBar(),
              // 输入栏与底栏间距 15；底栏下方到屏幕底部固定 15。
              // 底栏：未连接胶囊 | HID | 音频流信息；其下放飞鼠卡边 / 回中提示。
              const SizedBox(height: 15),
              Row(
                mainAxisAlignment: MainAxisAlignment.center,
                children: [
                  const _StatusChips(),
                  const SizedBox(width: 8),
                  const _HidChip(),
                  const SizedBox(width: 8),
                  Flexible(child: _StreamHint()),
                ],
              ),
              const _BottomHintBar(showNetwork: false),
              const SizedBox(height: 15),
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

/// MAC 模式全屏触控板（固定按键布局）：
///
/// 隐藏 AppBar / 方向键区 / 输入栏 / 底栏 / 三键条，整屏都是触控板；
/// - 左列（从上到下）：主页（打开资源管理器）、桌面（显示桌面）、Fn、空格
/// - 右列（从上到下）：Esc、Backspace、多功能键、Tab
/// - Fn：弹出「自定义按键」选择框（可多个，如 F4 / F5…，在设置中配置），
///   同时右侧多功能键面板以 Fn 层弹出（音量 ± / 上一首 / 下一首）
/// - 多功能键：弹出方向面板，显示 上 / 下 / 左 / 右 / OK
/// - 右上角只保留「切换 WIN」小胶囊（设置入口已按要求移除）
class _MacFullPad extends StatefulWidget {
  const _MacFullPad();

  @override
  State<_MacFullPad> createState() => _MacFullPadState();
}

/// MAC 全屏右下方浮层面板状态
enum _MacPanel { none, nav, fn }

class _MacFullPadState extends State<_MacFullPad> {
  _MacPanel _panel = _MacPanel.none;

  void _togglePanel(_MacPanel panel) {
    HapticFeedback.selectionClick();
    setState(() => _panel = _panel == panel ? _MacPanel.none : panel);
  }

  void _closePanel() {
    if (_panel == _MacPanel.none) return;
    HapticFeedback.selectionClick();
    setState(() => _panel = _MacPanel.none);
  }

  @override
  Widget build(BuildContext context) {
    final mq = MediaQuery.of(context);
    final pad = mq.padding;
    // MAC 全屏是横屏布局：以手机横屏短边 392.7dp 为基准 1.0，侧键与弹层
    // 按屏幕短边等比缩放（小屏收窄、平板放大），避免固定像素在别的设备上
    // 显得过小或过大——与 WIN 键盘按宽度取比例的自适应保持一致。
    final scale = (mq.size.shortestSide / 392.7).clamp(0.82, 1.8).toDouble();
    return Scaffold(
      backgroundColor: const Color(0xFF0D0F13),
      body: AnimatedBuilder(
        animation: AppSettings.instance,
        builder: (context, _) {
          final settings = AppSettings.instance;
          return Stack(
            children: [
              const Positioned.fill(
                child: Touchpad(
                  fullscreen: true,
                  showPlatformToggle: false,
                  showMouseButtons: false,
                ),
              ),
              // 飞鼠光标预览：不拦截触控板触摸（卡边/回中提示在 Touchpad 内统一显示）
              Positioned(
                left: pad.left + 12,
                top: pad.top + 12,
                child: const IgnorePointer(child: _CursorMap()),
              ),
              // 左列固定 4 键：主页 / 桌面 / Fn / 空格
              Positioned(
                left: pad.left + 8,
                top: pad.top + 8,
                bottom: pad.bottom + 8,
                child: Center(
                  child: _MacKeyColumn(
                    scale: scale,
                    children: [
                      _MacPadKey(
                        label: '主页',
                        macroId: 'explorer',
                        scale: scale,
                      ),
                      _MacPadKey(
                        label: '桌面',
                        macroId: 'show_desktop',
                        scale: scale,
                      ),
                      _MacPadKey(
                        label: 'Fn',
                        active: _panel == _MacPanel.fn,
                        onTap: () => _togglePanel(_MacPanel.fn),
                        scale: scale,
                      ),
                      _MacPadKey(label: '空格', macroId: 'space', scale: scale),
                    ],
                  ),
                ),
              ),
              // 右列固定 4 键：Esc / Backspace / 多功能键 / Tab
              Positioned(
                right: pad.right + 8,
                top: pad.top + 8,
                bottom: pad.bottom + 8,
                child: Center(
                  child: _MacKeyColumn(
                    scale: scale,
                    children: [
                      _MacPadKey(label: 'Esc', macroId: 'esc', scale: scale),
                      _MacPadKey(
                        label: 'Backspace',
                        macroId: 'backspace',
                        scale: scale,
                      ),
                      _MacPadKey(
                        label: '多功能键',
                        active: _panel != _MacPanel.none,
                        onTap: () => _togglePanel(_MacPanel.nav),
                        scale: scale,
                      ),
                      _MacPadKey(label: 'Tab', macroId: 'tab', scale: scale),
                    ],
                  ),
                ),
              ),
              // 弹出面板：右侧浮层（多功能方向键 / Fn 自定义键 + 多媒体层）
              if (_panel != _MacPanel.none)
                Positioned(
                  // 侧键列宽 76*scale + 20*scale 间隙，避免放大后弹层压到侧键
                  right: pad.right + 96 * scale,
                  top: pad.top + 8,
                  bottom: pad.bottom + 8,
                  child: Center(
                    child: _MacPopupPanel(
                      fnMode: _panel == _MacPanel.fn,
                      labels: settings.keyLabels,
                      fnKeys: settings.macFnKeys,
                      onClose: _closePanel,
                      scale: scale,
                    ),
                  ),
                ),
              // 右上角小型「切换 WIN」胶囊（设置入口已移除）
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
              // 弱网/断连状态提示：MAC 全屏没有底栏，放在屏幕底部居中并自动恢复
              Positioned(
                left: pad.left + 90,
                right: pad.right + 90,
                bottom: pad.bottom + 12,
                child: const IgnorePointer(child: _BottomHintBar()),
              ),
            ],
          );
        },
      ),
    );
  }
}

/// MAC 全屏右上角胶囊：只保留「切换 WIN」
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

/// MAC 全屏侧键列容器
class _MacKeyColumn extends StatelessWidget {
  const _MacKeyColumn({required this.children, this.scale = 1.0});

  final List<Widget> children;

  /// 相对手机横屏基准的等比缩放系数
  final double scale;

  @override
  Widget build(BuildContext context) {
    final out = <Widget>[];
    for (var i = 0; i < children.length; i++) {
      if (i > 0) out.add(SizedBox(height: 10 * scale));
      out.add(children[i]);
    }
    return Column(mainAxisSize: MainAxisSize.min, children: out);
  }
}

/// MAC 全屏按键：文字键（macroId 走 SmartKey 宏）+ 本地键（Fn / 多功能键，onTap）
class _MacPadKey extends StatefulWidget {
  const _MacPadKey({
    required this.label,
    this.macroId,
    this.active = false,
    this.onTap,
    this.scale = 1.0,
  });

  final String label;

  /// 发给电脑的宏名；本地键（Fn / 多功能键）传 null，走 [onTap]
  final String? macroId;
  final bool active;
  final VoidCallback? onTap;

  /// 相对手机横屏基准的等比缩放系数（键宽 76、键高 68、字号 13/11.5）
  final double scale;

  @override
  State<_MacPadKey> createState() => _MacPadKeyState();
}

class _MacPadKeyState extends State<_MacPadKey> with WidgetsBindingObserver {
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
    if (fire && widget.macroId != null) {
      HapticFeedback.lightImpact();
      unawaited(HidService.instance.macroKey(widget.macroId!));
    }
  }

  @override
  Widget build(BuildContext context) {
    final active = widget.active;
    final label = widget.label;
    final s = widget.scale;
    final fontSize = (label.length >= 4 ? 11.5 : 13.0) * s;
    return Listener(
      behavior: HitTestBehavior.opaque,
      onPointerDown: (e) => _press(e.pointer),
      onPointerUp: (e) {
        final wasDown = _down && _pointer == e.pointer;
        _release(e.pointer, fire: wasDown && widget.macroId != null);
        if (wasDown && widget.macroId == null) {
          HapticFeedback.lightImpact();
          widget.onTap?.call();
        }
      },
      onPointerCancel: (e) => _release(e.pointer, fire: false),
      child: AnimatedContainer(
        duration: const Duration(milliseconds: 90),
        width: 76 * s,
        height: 68 * s,
        decoration: BoxDecoration(
          color: _down
              ? const Color(0xFF2D6BFF).withValues(alpha: 0.42)
              : (active
                    ? const Color(0xFF2D6BFF).withValues(alpha: 0.18)
                    : const Color(0xFF151922).withValues(alpha: 0.72)),
          borderRadius: BorderRadius.circular(13 * s),
          border: Border.all(
            color: _down || active
                ? const Color(0xFF7FA6FF)
                : const Color(0xFF2A2F3A),
            width: _down ? 1.5 : 1,
          ),
        ),
        child: Center(
          child: Padding(
            padding: EdgeInsets.symmetric(horizontal: 5 * s),
            child: FittedBox(
              fit: BoxFit.scaleDown,
              child: Text(
                label,
                maxLines: 1,
                style: TextStyle(
                  fontSize: fontSize,
                  fontWeight: FontWeight.w700,
                  color: _down
                      ? Colors.white
                      : (active
                            ? const Color(0xFFBBD1FF)
                            : const Color(0xFFC6CEDA)),
                ),
              ),
            ),
          ),
        ),
      ),
    );
  }
}

/// 弹出面板容器：右侧浮层，带暗色背景与关闭按钮。
///
/// - [fnMode] = true：Fn 层 —— 左侧「Fn 自定义键」选择框（多个自定义键，如 F4），
///   右侧多功能键圆盘切到 Fn 层（音量 ± / 上一首 / 下一首）
/// - [fnMode] = false：多功能键面板 —— 主页的 上 / 下 / 左 / 右 / OK
class _MacPopupPanel extends StatelessWidget {
  const _MacPopupPanel({
    required this.fnMode,
    required this.labels,
    required this.fnKeys,
    required this.onClose,
    this.scale = 1.0,
  });

  final bool fnMode;
  final Map<String, String> labels;
  final List<String> fnKeys;
  final VoidCallback onClose;

  /// 相对手机横屏基准的等比缩放系数
  final double scale;

  @override
  Widget build(BuildContext context) {
    final s = scale;
    final dpad = MacDpad(
      fnActive: fnMode,
      size: (fnMode ? 172 : 188) * s,
      labels: labels,
    );
    return Container(
      padding: EdgeInsets.fromLTRB(12 * s, 10 * s, 12 * s, 12 * s),
      decoration: BoxDecoration(
        color: const Color(0xFF10141B).withValues(alpha: 0.95),
        borderRadius: BorderRadius.circular(22 * s),
        border: Border.all(color: const Color(0xFF2A3140)),
        boxShadow: [
          BoxShadow(
            color: Colors.black.withValues(alpha: 0.45),
            blurRadius: 22 * s,
            offset: Offset(0, 8 * s),
          ),
        ],
      ),
      child: Column(
        mainAxisSize: MainAxisSize.min,
        crossAxisAlignment: CrossAxisAlignment.center,
        children: [
          Row(
            mainAxisSize: MainAxisSize.min,
            children: [
              Text(
                fnMode ? 'Fn 自定义键' : '多功能键 · 方向 / OK',
                style: TextStyle(
                  fontSize: 11 * s,
                  fontWeight: FontWeight.w700,
                  color: const Color(0xFF8B94A3),
                ),
              ),
              SizedBox(width: 10 * s),
              GestureDetector(
                behavior: HitTestBehavior.opaque,
                onTap: onClose,
                child: Container(
                  width: 24 * s,
                  height: 24 * s,
                  decoration: BoxDecoration(
                    color: const Color(0xFF1A1F27),
                    borderRadius: BorderRadius.circular(12 * s),
                    border: Border.all(color: const Color(0xFF2A2F3A)),
                  ),
                  child: Icon(
                    Icons.close_rounded,
                    size: 14 * s,
                    color: const Color(0xFF9AA3B2),
                  ),
                ),
              ),
            ],
          ),
          SizedBox(height: 10 * s),
          Row(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.center,
            children: [
              if (fnMode) ...[
                _FnKeyGrid(keys: fnKeys, labels: labels, scale: s),
                SizedBox(width: 14 * s),
              ],
              dpad,
            ],
          ),
        ],
      ),
    );
  }
}

/// Fn 自定义键选择框：多列自定义按键（如 F4 / F5 / 自定义键），点按即发送对应宏。
class _FnKeyGrid extends StatelessWidget {
  const _FnKeyGrid({
    required this.keys,
    required this.labels,
    this.scale = 1.0,
  });

  final List<String> keys;
  final Map<String, String> labels;
  final double scale;

  @override
  Widget build(BuildContext context) {
    final rows = <Widget>[];
    for (var i = 0; i < keys.length; i += 2) {
      final row = <Widget>[];
      for (var j = i; j < i + 2 && j < keys.length; j++) {
        if (row.isNotEmpty) row.add(SizedBox(width: 8 * scale));
        row.add(
          _FnKeyButton(
            id: keys[j],
            label: AppSettings.macFnKeyLabel(keys[j], labels),
            scale: scale,
          ),
        );
      }
      if (rows.isNotEmpty) rows.add(SizedBox(height: 8 * scale));
      rows.add(Row(mainAxisSize: MainAxisSize.min, children: row));
    }
    return Column(mainAxisSize: MainAxisSize.min, children: rows);
  }
}

class _FnKeyButton extends StatefulWidget {
  const _FnKeyButton({required this.id, required this.label, this.scale = 1.0});

  final String id;
  final String label;
  final double scale;

  @override
  State<_FnKeyButton> createState() => _FnKeyButtonState();
}

class _FnKeyButtonState extends State<_FnKeyButton> {
  bool _down = false;

  @override
  Widget build(BuildContext context) {
    return GestureDetector(
      behavior: HitTestBehavior.opaque,
      onTapDown: (_) => setState(() => _down = true),
      onTapUp: (_) => setState(() => _down = false),
      onTapCancel: () => setState(() => _down = false),
      onTap: () {
        HapticFeedback.lightImpact();
        unawaited(HidService.instance.macroKey(widget.id));
      },
      child: AnimatedContainer(
        duration: const Duration(milliseconds: 90),
        width: 66 * widget.scale,
        height: 46 * widget.scale,
        alignment: Alignment.center,
        decoration: BoxDecoration(
          color: _down
              ? const Color(0xFF2D6BFF).withValues(alpha: 0.42)
              : const Color(0xFF1A1F27),
          borderRadius: BorderRadius.circular(12 * widget.scale),
          border: Border.all(
            color: _down ? const Color(0xFF7FA6FF) : const Color(0xFF2A2F3A),
          ),
        ),
        child: Padding(
          padding: EdgeInsets.symmetric(horizontal: 4 * widget.scale),
          child: FittedBox(
            fit: BoxFit.scaleDown,
            child: Text(
              widget.label,
              maxLines: 1,
              style: TextStyle(
                fontSize: 12 * widget.scale,
                fontWeight: FontWeight.w700,
                color: _down ? Colors.white : const Color(0xFFC6CEDA),
              ),
            ),
          ),
        ),
      ),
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
        final color = on ? const Color(0xFF26B36B) : const Color(0xFF6E7686);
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
              style: TextStyle(
                fontSize: 11,
                fontWeight: FontWeight.w600,
                color: color,
              ),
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
            : (anyConnected
                  ? const Color(0xFF26B36B)
                  : const Color(0xFF6E7686));
        final label = error != null
            ? '配对失败'
            : !anyConnected
            ? '未连接'
            : tcp.tcpConnected
            ? (tcp.tcpMode ?? 'TCP 已连')
            : (hid.channel == 'bt' ? 'HID 已连' : '已连接');
        final detail =
            error ??
            'BLE=${ble.connected} · HID=${hid.channel} · TCP=${tcp.tcpConnected}'
                '${tcp.tcpAddress == null ? '' : ' (${tcp.tcpAddress})'}';
        return Row(
          children: [
            Tooltip(
              message: detail,
              child: GestureDetector(
                onTap: (anyConnected && error == null)
                    ? null
                    : () async {
                        await LanDiscoveryService.instance.rescan();
                        await tcp.manualRefreshReconnect();
                      },
                child: Container(
                padding: const EdgeInsets.symmetric(
                  horizontal: 10,
                  vertical: 5,
                ),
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

/// 底栏音频流信息：保留「音频流直传 · 20ms · 延迟 xx ms」。
/// 弱网状态只用颜色表达（弱网橙、暂停/断连红），不再显示文字；
/// 详情放在 Tooltip 里，长按/悬停可见。
class _StreamHint extends StatelessWidget {
  const _StreamHint();

  @override
  Widget build(BuildContext context) {
    final controller = InputModeController.instance;
    final tcp = TransportService.instance;
    final audio = AudioService.instance;
    return AnimatedBuilder(
      animation: Listenable.merge([controller, tcp, audio]),
      builder: (context, _) {
        // 帧长是编码参数（Opus 20ms），延迟是实测的端到端时延：
        // 采集一帧 + 半程网络 RTT（ping/pong 测出来）+ 电脑端解码注入约 2ms。
        final mode = audio.mode;
        final lat = tcp.latencyMs;
        final latText = lat == null ? '延迟 --' : '延迟 $lat ms';
        final paused = controller.pointerPaused;
        final weak = !paused && tcp.linkQuality == LinkQuality.weak;
        final netColor = paused
            ? const Color(0xFFE85D5D)
            : weak
            ? const Color(0xFFF0A020)
            : const Color(0xFF5E6675);
        final netTip = paused
            ? '链路异常：触控/飞鼠已暂停，仅保留按键/语音/文字；恢复后自动继续'
            : weak
            ? '网络波动 · 已自动优化触控'
            : '';
        // 输入法出字模式（模式 1 / 2）不传音频流：只显示简短的输入法状态，
        // 但延迟、弱网、暂停等链路状态必须保留，不再被整段省略。
        if (mode.isImeText) {
          final auto = mode == VoiceMode.imeAutoSend;
          final alert = paused || weak;
          final tip = alert
              ? netTip
              : auto
              ? '输入法自动发送：手机输入法转文字后自动发到电脑'
              : '输入法手动发送：手机输入法转文字后点输入栏箭头发送';
          return Tooltip(
            message: tip,
            child: Row(
              mainAxisSize: MainAxisSize.min,
              children: [
                Container(
                  width: 6,
                  height: 6,
                  decoration: BoxDecoration(
                    color: alert ? netColor : const Color(0xFF26B36B),
                    shape: BoxShape.circle,
                  ),
                ),
                const SizedBox(width: 6),
                Flexible(
                  child: Text(
                    '${auto ? '输入法 · 自动发送' : '输入法 · 手动发送'} · $latText',
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                    style: TextStyle(
                      fontSize: 11,
                      color: alert ? netColor : const Color(0xFF8B94A3),
                    ),
                  ),
                ),
              ],
            ),
          );
        }
        final tip = paused
            ? netTip
            : weak
            ? netTip
            : '音频流直传 · 端到端延迟';
        return Tooltip(
          message: tip,
          child: Row(
            mainAxisSize: MainAxisSize.min,
            children: [
              if (paused || weak) ...[
                Container(
                  width: 6,
                  height: 6,
                  decoration: BoxDecoration(
                    color: netColor,
                    shape: BoxShape.circle,
                  ),
                ),
                const SizedBox(width: 6),
              ],
              Flexible(
                child: Text(
                  '音频流直传 · 20ms · $latText',
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                  style: TextStyle(fontSize: 11, color: netColor),
                ),
              ),
            ],
          ),
        );
      },
    );
  }
}

/// 底栏状态提示行：飞鼠卡边/回中提示；MAC 全屏（没有底栏）时同时承载
/// 弱网/断连暂停状态与弱网软提示。弱网恢复后由 InputModeController /
/// TransportService 自动恢复指针，无需手动确认。
class _BottomHintBar extends StatelessWidget {
  const _BottomHintBar({this.showNetwork = true});

  /// 是否展示弱网/断连状态（WIN 底栏已精简显示，MAC 全屏需要）。
  final bool showNetwork;

  @override
  Widget build(BuildContext context) {
    final controller = InputModeController.instance;
    final link = CursorLink.instance;
    final tcp = TransportService.instance;
    return AnimatedBuilder(
      animation: Listenable.merge([controller, link, tcp, AirMouse.instance]),
      builder: (context, _) {
        final children = <Widget>[];
        if (showNetwork) {
          if (controller.pointerPaused) {
            children.add(const _NetColorBar(severe: true));
          } else if (tcp.linkQuality == LinkQuality.weak) {
            children.add(const _NetColorBar(severe: false));
          }
        }
        if (controller.mode == InputMode.airmouse && link.hint != null) {
          children.add(const _AirHint());
        }
        if (children.isEmpty) return const SizedBox.shrink();
        return Padding(
          padding: const EdgeInsets.only(top: 4),
          child: Wrap(
            alignment: WrapAlignment.center,
            crossAxisAlignment: WrapCrossAlignment.center,
            spacing: 6,
            runSpacing: 4,
            children: children,
          ),
        );
      },
    );
  }
}

/// 弱网 / 断连状态：只用颜色小色条提示（橙=弱网，红=暂停/断连），
/// 不显示文字；详情放在 Tooltip 里。MAC 全屏没有底栏时使用。
class _NetColorBar extends StatelessWidget {
  const _NetColorBar({required this.severe});

  final bool severe;

  @override
  Widget build(BuildContext context) {
    final color = severe ? const Color(0xFFE85D5D) : const Color(0xFFF0A020);
    return Tooltip(
      message: severe ? '链路异常：触控/飞鼠已暂停，恢复后自动继续' : '网络波动 · 已自动优化触控',
      child: Container(
        width: 30,
        height: 5,
        decoration: BoxDecoration(
          color: color,
          borderRadius: BorderRadius.circular(3),
        ),
      ),
    );
  }
}

/// 飞鼠状态提示（卡边 / 回中结果），显示在底栏，2 秒后自动消失。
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
          padding: const EdgeInsets.symmetric(horizontal: 9, vertical: 4),
          decoration: BoxDecoration(
            color: const Color(0xFF1A1206).withValues(alpha: 0.9),
            borderRadius: BorderRadius.circular(8),
            border: Border.all(color: const Color(0xFF6B4A12)),
          ),
          child: Row(
            mainAxisSize: MainAxisSize.min,
            children: [
              const Icon(
                Icons.info_outline_rounded,
                size: 12,
                color: Color(0xFFF0A020),
              ),
              const SizedBox(width: 5),
              Text(
                text,
                style: const TextStyle(
                  fontSize: 10.5,
                  color: Color(0xFFE8C88A),
                ),
              ),
            ],
          ),
        );
      },
    );
  }
}

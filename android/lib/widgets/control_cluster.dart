import 'package:flutter/services.dart';
import 'package:material_ui/material_ui.dart';

import 'smart_key.dart';

/// 中间控制区（纯图标）：
///
/// ```
///   [主页]        ↑         [退出]
///   [ Fn ]     ← OK →       [自定义3]
///   [空格]        ↓         [自定义2]
/// ```
///
/// - Fn 是一个开关：点亮后方向键变成多媒体键（音量± / 上一首 / 下一首）
/// - 所有键都走 [SmartKey]，支持单击 / 长按 / 双击（双击需电脑端配置）
/// - 尺寸按可用宽度自适应：圆盘尽量吃满剩余宽度（相对旧版 168 约放大一倍），
///   左右侧键列与圆盘等高，按键高度/字号/图标同步放大
class ControlCluster extends StatefulWidget {
  const ControlCluster({super.key});

  @override
  State<ControlCluster> createState() => _ControlClusterState();
}

class _ControlClusterState extends State<ControlCluster> {
  /// Fn 锁存状态：开 → 方向键走多媒体
  bool _fn = false;

  void _toggleFn() {
    HapticFeedback.mediumImpact();
    setState(() => _fn = !_fn);
  }

  @override
  Widget build(BuildContext context) {
    return LayoutBuilder(builder: (context, constraints) {
      final w = constraints.maxWidth;
      const gap = 8.0;

      // 圆盘直径：占可用宽度 55%（上限 300 防止平板过大）
      final dpad = (w * 0.55).clamp(180.0, 300.0);
      // 侧键列宽：吃掉剩余宽度平分，下限 64、上限 120
      final sideW = ((w - dpad - gap * 2) / 2).clamp(64.0, 120.0);
      // 侧键是横向长方形（宽:高 ≈ 1.6:1）——原来按圆盘高度三等分成高瘦方块，
      // 手指按上去像在点竖条，视觉上也和圆盘不协调。
      final keyH = sideW / 1.6;
      // 三键 + 两个间隙 = 整列高度，整列在圆盘高度里居中
      final colH = keyH * 3 + gap * 2;

      Widget sideCol(List<Widget> keys) => SizedBox(
            width: sideW,
            height: colH,
            child: Column(
              mainAxisAlignment: MainAxisAlignment.spaceBetween,
              children: keys,
            ),
          );

      return Row(
        mainAxisAlignment: MainAxisAlignment.spaceBetween,
        crossAxisAlignment: CrossAxisAlignment.center,
        children: [
          // 左列：主页 / Fn / 空格
          sideCol([
            _SideKey(
              macroId: 'home',
              icon: Icons.home_outlined,
              width: sideW,
              height: keyH,
            ),
            _SideKey(
              label: 'Fn',
              active: _fn,
              onTap: _toggleFn,
              width: sideW,
              height: keyH,
            ),
            _SideKey(
              macroId: 'space',
              icon: Icons.space_bar_rounded,
              width: sideW,
              height: keyH,
            ),
          ]),
          // 中间：圆形方向键
          MacDpad(fnActive: _fn, size: dpad),
          // 右列：退出 / 自定义 3 / 自定义 2
          sideCol([
            _SideKey(
              macroId: 'esc',
              icon: Icons.exit_to_app_rounded,
              width: sideW,
              height: keyH,
            ),
            _SideKey(
              macroId: 'custom3',
              icon: Icons.bolt_rounded,
              width: sideW,
              height: keyH,
            ),
            _SideKey(
              macroId: 'custom2',
              icon: Icons.star_border_rounded,
              width: sideW,
              height: keyH,
            ),
          ]),
        ],
      );
    });
  }
}

class _SideKey extends StatefulWidget {
  const _SideKey({
    this.macroId,
    this.icon,
    this.label,
    this.active = false,
    this.onTap,
    required this.width,
    required this.height,
  });

  /// 发给电脑的宏名（Fn 这种纯本地键传 null）
  final String? macroId;
  final IconData? icon;

  /// 有 label 时不显示图标（Fn 这类需要文字标识的键）
  final String? label;
  final bool active;

  /// 纯本地行为（Fn），不发给电脑
  final VoidCallback? onTap;

  final double width;
  final double height;

  @override
  State<_SideKey> createState() => _SideKeyState();
}

class _SideKeyState extends State<_SideKey> {
  bool _down = false;

  static const _accent = Color(0xFF2D6BFF);

  Widget _face() {
    final color = _down
        ? Colors.white
        : (widget.active ? _accent : const Color(0xFF9AA3B2));
    // 字号/图标随按键高度缩放
    final iconSize = (widget.height * 0.46).clamp(22.0, 34.0);
    final fontSize = (widget.height * 0.34).clamp(16.0, 24.0);
    return AnimatedContainer(
      duration: const Duration(milliseconds: 90),
      width: widget.width,
      height: widget.height,
      decoration: BoxDecoration(
        color: _down
            ? _accent.withValues(alpha: 0.38)
            : (widget.active
                ? _accent.withValues(alpha: 0.18)
                : const Color(0xFF1A1F27)),
        borderRadius: BorderRadius.circular(16),
        border: Border.all(
          color: _down || widget.active ? _accent : const Color(0xFF2A2F3A),
          width: _down ? 2 : (widget.active ? 1.6 : 1),
        ),
        boxShadow: _down
            ? [BoxShadow(color: _accent.withValues(alpha: 0.35), blurRadius: 14)]
            : null,
      ),
      child: Center(
        child: widget.label != null
            ? Text(
                widget.label!,
                style: TextStyle(
                  fontSize: fontSize,
                  fontWeight: FontWeight.w700,
                  letterSpacing: 0.5,
                  color: color,
                ),
              )
            : Icon(widget.icon, size: iconSize, color: color),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final face = AnimatedScale(
      scale: _down ? 0.94 : 1.0,
      duration: const Duration(milliseconds: 90),
      curve: Curves.easeOut,
      child: _face(),
    );
    // Fn：纯本地开关
    if (widget.macroId == null) {
      return GestureDetector(
        behavior: HitTestBehavior.opaque,
        onTapDown: (_) => setState(() => _down = true),
        onTapUp: (_) => setState(() => _down = false),
        onTapCancel: () => setState(() => _down = false),
        onTap: widget.onTap,
        child: face,
      );
    }
    return SmartKey(
      macroId: widget.macroId!,
      onDown: () => setState(() => _down = true),
      onUp: () => setState(() => _down = false),
      child: face,
    );
  }
}

/// Mac 风格圆形方向键：外环四个方向 + 中心 OK（确认 / 回车）
class MacDpad extends StatefulWidget {
  const MacDpad({super.key, this.fnActive = false, this.size = 168});

  /// Fn 打开时四个方向变成多媒体键
  final bool fnActive;

  /// 圆盘直径（由外层按可用宽度计算）
  final double size;

  @override
  State<MacDpad> createState() => _MacDpadState();
}

class _MacDpadState extends State<MacDpad> {
  String? _active;

  double get _size => widget.size;
  // 单个方向键命中区 / 图标 / OK 字号，按圆盘直径等比缩放（基准 168）
  double get _hit => _size * 0.31;
  double get _arrowIcon => _size * 0.18;
  double get _okFont => _size * 0.10;

  /// 方向 → 实际发给电脑的宏名
  String _macroOf(String dir) {
    if (!widget.fnActive) return dir;
    switch (dir) {
      case 'up':
        return 'volumeup';
      case 'down':
        return 'volumedown';
      case 'left':
        return 'mediaback';
      case 'right':
        return 'mediaforward';
    }
    return dir;
  }

  IconData _iconOf(String dir) {
    if (!widget.fnActive) {
      switch (dir) {
        case 'up':
          return Icons.keyboard_arrow_up;
        case 'down':
          return Icons.keyboard_arrow_down;
        case 'left':
          return Icons.keyboard_arrow_left;
        default:
          return Icons.keyboard_arrow_right;
      }
    }
    switch (dir) {
      case 'up':
        return Icons.volume_up_rounded;
      case 'down':
        return Icons.volume_down_rounded;
      case 'left':
        return Icons.fast_rewind_rounded;
      default:
        return Icons.fast_forward_rounded;
    }
  }

  Widget _arrow({required String dir, required Alignment align}) {
    final on = _active == dir;
    final accent =
        widget.fnActive ? const Color(0xFF2D6BFF) : const Color(0xFF26B36B);
    return Align(
      alignment: align,
      child: SmartKey(
        macroId: _macroOf(dir),
        haptic: false,
        onDown: () => setState(() => _active = dir),
        onUp: () => setState(() => _active = null),
        child: AnimatedContainer(
          duration: const Duration(milliseconds: 90),
          width: _hit,
          height: _hit,
          alignment: Alignment.center,
          decoration: BoxDecoration(
            shape: BoxShape.circle,
            color: on ? accent.withValues(alpha: 0.30) : Colors.transparent,
            border: on ? Border.all(color: accent, width: 1.5) : null,
          ),
          child: Icon(
            _iconOf(dir),
            size: _arrowIcon,
            color: on ? Colors.white : const Color(0xFF9AA3B2),
          ),
        ),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    return AnimatedContainer(
      duration: const Duration(milliseconds: 150),
      width: _size,
      height: _size,
      decoration: BoxDecoration(
        shape: BoxShape.circle,
        color: const Color(0xFF15191F),
        border: Border.all(
          color: widget.fnActive
              ? const Color(0xFF2D6BFF).withValues(alpha: 0.7)
              : const Color(0xFF2C323D),
          width: 1.5,
        ),
      ),
      child: Stack(
        children: [
          _arrow(dir: 'up', align: Alignment.topCenter),
          _arrow(dir: 'down', align: Alignment.bottomCenter),
          _arrow(dir: 'left', align: Alignment.centerLeft),
          _arrow(dir: 'right', align: Alignment.centerRight),
          Center(
            child: SmartKey(
              macroId: 'ok',
              onDown: () => setState(() => _active = 'center'),
              onUp: () => setState(() => _active = null),
              child: AnimatedContainer(
                duration: const Duration(milliseconds: 90),
                width: _hit,
                height: _hit,
                alignment: Alignment.center,
                decoration: BoxDecoration(
                  shape: BoxShape.circle,
                  color: _active == 'center'
                      ? const Color(0xFF2D6BFF)
                      : const Color(0xFF1F2530),
                  border: Border.all(color: const Color(0xFF39404D)),
                ),
                child: Text(
                  'OK',
                  style: TextStyle(
                    fontSize: _okFont,
                    fontWeight: FontWeight.w700,
                    letterSpacing: 0.5,
                    color: _active == 'center'
                        ? Colors.white
                        : const Color(0xFF8B94A3),
                  ),
                ),
              ),
            ),
          ),
        ],
      ),
    );
  }
}

import 'package:flutter/services.dart';
import 'package:material_ui/material_ui.dart';

import '../services/app_settings.dart';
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
/// - 尺寸按可用宽度自适应：圆盘占可用宽度 56%，左右侧键列与圆盘等高，
///   按键高度/字号/图标同步放大；配合页面左右 6 的窄留白整体更饱满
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
    return AnimatedBuilder(
      animation: AppSettings.instance,
      builder: (context, _) {
        final labels = AppSettings.instance.keyLabels;
        String labelOf(String id, String fallback) {
          final custom = labels[id];
          return (custom == null || custom.isEmpty) ? fallback : custom;
        }

        return LayoutBuilder(
          builder: (context, constraints) {
            final w = constraints.maxWidth;
            final h = constraints.maxHeight;
            // 列间距从 8 收紧到 6，把宽度让给方向盘与侧键
            const gap = 6.0;

            // 超宽屏（平板/折叠屏）限宽：圆盘上限 300 + 两侧侧键上限 120 +
            // 两道列间距 6 = 552，再宽就居中留白，避免圆盘与侧键被 Row 拉开大缝。
            const maxClusterWidth = 552.0;
            final cw = w > maxClusterWidth ? maxClusterWidth : w;

            // 按键尺寸只按屏幕宽度取基准值，不随键盘区高度放大（左右侧键
            // 拉高/拉宽既难看也没有意义）。键盘区高度不足时（如输入框多行
            // 撑高、触控板拖到上限）才按比例整体缩小，保证不溢出。
            if (h.isFinite && h < 48) return const SizedBox.shrink();
            final baseDpad = (cw * 0.56).clamp(180.0, 300.0);
            final baseSideW = ((cw - baseDpad - gap * 2) / 2).clamp(
              64.0,
              120.0,
            );
            // 上限 72 覆盖圆盘最大 300 时的（300-18)/4 = 70.5，保证侧键列
            // 与圆盘始终等高对齐（原来上限 52 会在宽屏上让侧键列比圆盘矮）。
            final baseKeyH = ((baseDpad - gap * 3) / 4).clamp(36.0, 72.0);
            final baseColH = baseKeyH * 4 + gap * 3;
            final scale = h.isFinite && h < baseColH ? h / baseColH : 1.0;
            final dpad = baseDpad * scale;
            final sideW = baseSideW * scale;
            final keyH = baseKeyH * scale;
            final colH = baseColH * scale;

            Widget sideCol(List<Widget> keys) => SizedBox(
              width: sideW,
              height: colH,
              child: Column(
                mainAxisAlignment: MainAxisAlignment.spaceBetween,
                children: keys,
              ),
            );

            final row = Row(
              mainAxisAlignment: MainAxisAlignment.spaceBetween,
              crossAxisAlignment: CrossAxisAlignment.center,
              children: [
                // 左列：Home / Cus1 / Fn / Space
                sideCol([
                  _SideKey(
                    label: labelOf('home', 'Home'),
                    macroId: 'home',
                    width: sideW,
                    height: keyH,
                  ),
                  _SideKey(
                    label: labelOf('custom1', 'F4'),
                    macroId: 'custom1',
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
                    label: labelOf('space', 'Space'),
                    macroId: 'space',
                    width: sideW,
                    height: keyH,
                  ),
                ]),
                // 中间：圆形方向键
                MacDpad(fnActive: _fn, size: dpad, labels: labels),
                // 右列：Esc/Del / Cus2 / P/P / Tab
                sideCol([
                  _SideKey(
                    label: labelOf('esc', 'Esc/Del'),
                    macroId: 'esc',
                    width: sideW,
                    height: keyH,
                  ),
                  _SideKey(
                    label: labelOf('custom2', 'Backspace'),
                    macroId: 'custom2',
                    width: sideW,
                    height: keyH,
                  ),
                  _SideKey(
                    label: labelOf('custom3', 'P/P'),
                    macroId: 'custom3',
                    width: sideW,
                    height: keyH,
                  ),
                  _SideKey(
                    label: labelOf('tab', 'Tab'),
                    macroId: 'tab',
                    width: sideW,
                    height: keyH,
                  ),
                ]),
              ],
            );
            if (w > maxClusterWidth) {
              return Center(
                child: SizedBox(width: cw, child: row),
              );
            }
            return row;
          },
        );
      },
    );
  }
}

class _SideKey extends StatefulWidget {
  const _SideKey({
    this.macroId,
    this.label,
    this.active = false,
    this.onTap,
    required this.width,
    required this.height,
  });

  /// 发给电脑的宏名（Fn 这种纯本地键传 null）
  final String? macroId;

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
    // 文字键字号随按键高度缩放
    final fontSize = (widget.height * 0.24).clamp(11.0, 13.0);
    // 尺寸由外层布局每一帧实时给出，不能用 AnimatedContainer 过渡：
    // 拖动分割线时父级高度瞬间变化，尺寸动画滞后会导致侧键列溢出。
    return Container(
      width: widget.width,
      height: widget.height,
      decoration: BoxDecoration(
        color: _down
            ? _accent.withValues(alpha: 0.38)
            : (widget.active
                  ? _accent.withValues(alpha: 0.18)
                  : const Color(0xFF1A1F27)),
        borderRadius: BorderRadius.circular(15),
        border: Border.all(
          color: _down || widget.active ? _accent : const Color(0xFF2A2F3A),
          width: _down ? 2 : (widget.active ? 1.6 : 1),
        ),
        boxShadow: _down
            ? [
                BoxShadow(
                  color: _accent.withValues(alpha: 0.35),
                  blurRadius: 14,
                ),
              ]
            : null,
      ),
      child: Center(
        child: Padding(
          padding: const EdgeInsets.symmetric(horizontal: 4),
          child: FittedBox(
            fit: BoxFit.scaleDown,
            child: Text(
              widget.label ?? '',
              maxLines: 1,
              style: TextStyle(
                fontSize: fontSize,
                fontWeight: FontWeight.w700,
                letterSpacing: 0.2,
                color: color,
              ),
            ),
          ),
        ),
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
  const MacDpad({
    super.key,
    this.fnActive = false,
    this.size = 168,
    this.labels = const <String, String>{},
  });

  /// Fn 打开时四个方向变成多媒体键
  final bool fnActive;

  /// 电脑端下发的自定义键面名称（按键 id → 显示文本）
  final Map<String, String> labels;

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
  double get _arrowIcon => _size * 0.15;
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
          return Icons.arrow_upward_rounded;
        case 'down':
          return Icons.arrow_downward_rounded;
        case 'left':
          return Icons.arrow_back_rounded;
        default:
          return Icons.arrow_forward_rounded;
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
    final accent = widget.fnActive
        ? const Color(0xFF2D6BFF)
        : const Color(0xFF26B36B);
    return Align(
      alignment: align,
      child: SmartKey(
        macroId: _macroOf(dir),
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
          child: (() {
            final custom = widget.labels[dir];
            if (!widget.fnActive && custom != null && custom.isNotEmpty) {
              return Padding(
                padding: const EdgeInsets.symmetric(horizontal: 2),
                child: FittedBox(
                  fit: BoxFit.scaleDown,
                  child: Text(
                    custom,
                    maxLines: 1,
                    style: TextStyle(
                      fontSize: _arrowIcon * 0.62,
                      fontWeight: FontWeight.w700,
                      color: on ? Colors.white : const Color(0xFF9AA3B2),
                    ),
                  ),
                ),
              );
            }
            return Icon(
              _iconOf(dir),
              size: _arrowIcon,
              color: on ? Colors.white : const Color(0xFF9AA3B2),
            );
          })(),
        ),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    // 直径随键盘区高度实时变化，不能用尺寸过渡动画（会与侧键列宽度计算错位）
    return Container(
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
                child: Padding(
                  padding: const EdgeInsets.symmetric(horizontal: 3),
                  child: FittedBox(
                    fit: BoxFit.scaleDown,
                    child: Text(
                      (widget.labels['ok']?.isNotEmpty ?? false)
                          ? widget.labels['ok']!
                          : 'OK',
                      maxLines: 1,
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
            ),
          ),
        ],
      ),
    );
  }
}

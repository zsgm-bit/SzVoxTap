import 'dart:async';

import 'package:flutter/services.dart';
import 'package:material_ui/material_ui.dart';

import '../services/hid_service.dart';

/// 鼠标三键条：左 40% / 中 20% / 右 40%（flex 4:2:4）。
///
/// 贴边一体成型：无左右内缩、无外框和圆角，只有顶部一条细分隔线；
/// 底部圆角由外层卡片 ClipRRect 裁切。按键常态凸起、按下凹陷下移 1px，
/// 用 BoxDecoration 的渐变 + boxShadow 模拟 CSS 的内高光/投影。
class MouseButtonBar extends StatelessWidget {
  const MouseButtonBar({super.key});

  @override
  Widget build(BuildContext context) {
    final hid = HidService.instance;
    return AnimatedBuilder(
      animation: hid,
      builder: (context, _) {
        return Opacity(
          opacity: hid.ready ? 1 : 0.45,
          child: Container(
            height: 48,
            decoration: const BoxDecoration(
              color: Color(0xFF1C2028),
              border: Border(top: BorderSide(color: Color(0xFF2A2F3A), width: 1)),
            ),
            child: Row(
              children: [
                const Expanded(
                  flex: 4,
                  child: _MouseButton(name: 'left', label: '左键', icon: Icons.mouse, side: _Side.left),
                ),
                const _Divider(),
                const Expanded(
                  flex: 2,
                  child: _MouseButton(name: 'middle', label: '中键', icon: Icons.ads_click, side: _Side.none),
                ),
                const _Divider(),
                const Expanded(
                  flex: 4,
                  child: _MouseButton(name: 'right', label: '右键', icon: Icons.mouse, side: _Side.right),
                ),
              ],
            ),
          ),
        );
      },
    );
  }
}

class _Divider extends StatelessWidget {
  const _Divider();

  @override
  Widget build(BuildContext context) {
    return const Align(
      child: SizedBox(
        width: 1.5,
        height: 19,
        child: ColoredBox(color: Color(0xFF2A2F3A)),
      ),
    );
  }
}

enum _Side { left, right, none }

class _MouseButton extends StatefulWidget {
  const _MouseButton({
    required this.name,
    required this.label,
    required this.icon,
    required this.side,
  });

  final String name;
  final String label;
  final IconData icon;
  final _Side side;

  @override
  State<_MouseButton> createState() => _MouseButtonState();
}

class _MouseButtonState extends State<_MouseButton> {
  bool _down = false;

  Future<void> _press(bool down) async {
    if (_down == down) return;
    setState(() => _down = down);
    if (down) HapticFeedback.selectionClick();
    await HidService.instance.button(widget.name, down);
  }

  @override
  void dispose() {
    if (_down) unawaited(HidService.instance.button(widget.name, false));
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    // 常态凸起：底色 #20252F + 顶部内高光 + 底部投影。
    // 按下凹陷：底色加深、整体下移 1px、阴影转内凹。
    // 按下：高对比绿色实底 + 外发光，手指一眼能看到按中了哪个键
    final decoration = _down
        ? const BoxDecoration(
            color: Color(0xFF26B36B),
            boxShadow: [
              BoxShadow(
                color: Color(0x8026B36B),
                offset: Offset(0, 0),
                blurRadius: 14,
              ),
              BoxShadow(
                color: Color(0x66000000),
                offset: Offset(0, 2),
                blurRadius: 4,
              ),
            ],
          )
        : const BoxDecoration(
            color: Color(0xFF20252F),
            boxShadow: [
              BoxShadow(
                color: Color(0xFF40454E),
                offset: Offset(0, -1),
                blurRadius: 0,
              ),
              BoxShadow(
                color: Color(0x50000000),
                offset: Offset(0, 2),
                blurRadius: 3,
              ),
            ],
          );
    final iconColor =
        _down ? Colors.white : const Color(0xFF8B94A3);
    return Listener(
      onPointerDown: (_) => _press(true),
      onPointerUp: (_) => _press(false),
      onPointerCancel: (_) => _press(false),
      child: AnimatedContainer(
        duration: const Duration(milliseconds: 120),
        transform: Matrix4.translationValues(0, _down ? 1 : 0, 0),
        decoration: decoration,
        child: Center(
          child: Row(
            mainAxisSize: MainAxisSize.min,
            children: [
              // 左/右键：鼠标轮廓 + 对应半边键填充（opacity .8）；中键用滚轮图标。
              _MouseGlyph(side: widget.side, color: iconColor),
              const SizedBox(width: 7),
              Text(
                widget.label,
                style: TextStyle(
                  fontSize: 12,
                  fontWeight: FontWeight.w500,
                  color: _down ? Colors.white : const Color(0xFF9AA3B2),
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }
}

/// 按原型 SVG 自绘：鼠标圆角矩形轮廓 + 中缝，左/右半边键填充。
class _MouseGlyph extends StatelessWidget {
  const _MouseGlyph({required this.side, required this.color});

  final _Side side;
  final Color color;

  @override
  Widget build(BuildContext context) {
    return SizedBox(
      width: 15,
      height: 15,
      child: CustomPaint(painter: _GlyphPainter(side: side, color: color)),
    );
  }
}

class _GlyphPainter extends CustomPainter {
  const _GlyphPainter({required this.side, required this.color});

  final _Side side;
  final Color color;

  @override
  void paint(Canvas canvas, Size size) {
    final s = size.width / 24.0;
    canvas.save();
    canvas.scale(s);
    final stroke = Paint()
      ..style = PaintingStyle.stroke
      ..strokeWidth = 1.6
      ..color = color;
    final fill = Paint()
      ..style = PaintingStyle.fill
      ..color = color.withValues(alpha: 0.8);

    // 鼠标外轮廓：x 7..17, y 3..21, 圆角 5
    final body = RRect.fromRectAndRadius(
      const Rect.fromLTWH(7, 3, 10, 18), const Radius.circular(5));
    canvas.drawRRect(body, stroke);
    if (side == _Side.none) {
      // 中键：滚轮条
      canvas.drawRRect(
        RRect.fromRectAndRadius(
          const Rect.fromLTWH(11, 5, 2, 5), const Radius.circular(1)),
        fill);
    } else {
      // 中缝：上半竖线 + 横向分界
      canvas.drawLine(const Offset(12, 3), const Offset(12, 10), stroke);
      canvas.drawLine(const Offset(7, 10), const Offset(17, 10), stroke);
      // 半边键填充：左键 x 7..12、右键 x 12..17，y 3.5..10
      final half = side == _Side.left
          ? const Rect.fromLTWH(7, 3.5, 5, 6.5)
          : const Rect.fromLTWH(12, 3.5, 5, 6.5);
      canvas.drawRRect(
        RRect.fromRectAndRadius(half, const Radius.circular(3)), fill);
    }
    canvas.restore();
  }

  @override
  bool shouldRepaint(covariant _GlyphPainter old) =>
      old.side != side || old.color != color;
}

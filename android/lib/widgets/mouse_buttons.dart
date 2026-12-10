import 'dart:async';

import 'package:flutter/services.dart';
import 'package:material_ui/material_ui.dart';

import '../services/hid_service.dart';

/// 触控板下方的鼠标三键条（左 / 中 / 右）。
///
/// 存在的理由：手机系统会全局拦截「三指截屏」「双指识屏」这类多指手势，
/// App 内部再怎么调手势判定也抢不过系统，所以把左中右键做成实体按钮，
/// 这条路径完全不经过系统手势识别，任何机型都不会冲突。
///
/// 按下即发 button(down)，抬起发 button(up)，因此按住左键再在触控板上
/// 滑动 = 标准拖拽。
class MouseButtonBar extends StatelessWidget {
  const MouseButtonBar({super.key});

  @override
  Widget build(BuildContext context) {
    final hid = HidService.instance;
    return AnimatedBuilder(
      animation: hid,
      builder: (context, _) {
        final enabled = hid.ready;
        return Opacity(
          opacity: enabled ? 1 : 0.45,
          child: SizedBox(
            height: 46,
            child: Row(
              children: [
                Expanded(child: _MouseButton(name: 'left', label: '左键', icon: Icons.mouse)),
                const SizedBox(width: 8),
                Expanded(child: _MouseButton(name: 'middle', label: '中键', icon: Icons.ads_click)),
                const SizedBox(width: 8),
                Expanded(child: _MouseButton(name: 'right', label: '右键', icon: Icons.mouse_outlined)),
              ],
            ),
          ),
        );
      },
    );
  }
}

class _MouseButton extends StatefulWidget {
  const _MouseButton({
    required this.name,
    required this.label,
    required this.icon,
  });

  final String name;
  final String label;
  final IconData icon;

  @override
  State<_MouseButton> createState() => _MouseButtonState();
}

class _MouseButtonState extends State<_MouseButton> {
  bool _down = false;
  static const _accent = Color(0xFF26B36B);

  Future<void> _press(bool down) async {
    if (_down == down) return;
    setState(() => _down = down);
    if (down) HapticFeedback.selectionClick();
    await HidService.instance.button(widget.name, down);
  }

  @override
  void dispose() {
    // 页面被销毁时避免按键卡在按下状态
    if (_down) unawaited(HidService.instance.button(widget.name, false));
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return Listener(
      onPointerDown: (_) => _press(true),
      onPointerUp: (_) => _press(false),
      onPointerCancel: (_) => _press(false),
      child: AnimatedContainer(
        duration: const Duration(milliseconds: 80),
        decoration: BoxDecoration(
          color: _down
              ? _accent.withValues(alpha: 0.32)
              : const Color(0xFF1A1F27),
          borderRadius: BorderRadius.circular(14),
          border: Border.all(
            color: _down ? _accent : const Color(0xFF2A2F3A),
            width: _down ? 1.8 : 1,
          ),
          boxShadow: _down
              ? [BoxShadow(color: _accent.withValues(alpha: 0.30), blurRadius: 12)]
              : null,
        ),
        child: Row(
          mainAxisAlignment: MainAxisAlignment.center,
          children: [
            Icon(
              widget.icon,
              size: 16,
              color: _down ? Colors.white : const Color(0xFF8B94A3),
            ),
            const SizedBox(width: 6),
            Text(
              widget.label,
              style: TextStyle(
                fontSize: 13,
                fontWeight: FontWeight.w700,
                color: _down ? Colors.white : const Color(0xFF9AA3B2),
              ),
            ),
          ],
        ),
      ),
    );
  }
}

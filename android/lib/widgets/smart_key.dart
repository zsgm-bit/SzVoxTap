import 'dart:async';

import 'package:flutter/services.dart';
import 'package:material_ui/material_ui.dart';

import '../services/app_settings.dart';
import '../services/hid_service.dart';

/// 一个按键的 单击 / 长按 / 双击 判定，所有按键共用。
///
/// - **单击**：松手立刻发（零延迟）
/// - **长按**：按住 500ms 发 `<id>.long`，松手不再发单击
/// - **双击**：只有电脑端给这个键配了「双击」才开启 250ms 窗口，
///   没配的键完全不受影响（不会拖慢方向键）
class SmartKey extends StatefulWidget {
  const SmartKey({
    super.key,
    required this.macroId,
    required this.child,
    this.onDown,
    this.onUp,
    this.haptic = true,
  });

  /// 发给电脑的宏名，如 home / up / ok（Fn 打开时方向键传 volumeup 等）
  final String macroId;
  final Widget child;
  final VoidCallback? onDown;
  final VoidCallback? onUp;
  final bool haptic;

  @override
  State<SmartKey> createState() => _SmartKeyState();
}

class _SmartKeyState extends State<SmartKey> {
  Timer? _holdTimer;
  Timer? _tapTimer;
  bool _down = false;
  bool _longFired = false;
  bool _isDoubleTap = false;

  bool get _doubleEnabled =>
      AppSettings.instance.doubleKeys.contains(widget.macroId);

  void _press() {
    // 250ms 内又按下 → 本次是双击的第二下
    if (_tapTimer != null) {
      _tapTimer!.cancel();
      _tapTimer = null;
      _isDoubleTap = true;
    } else {
      _isDoubleTap = false;
    }
    _down = true;
    _longFired = false;
    widget.onDown?.call();

    _holdTimer?.cancel();
    _holdTimer = Timer(const Duration(milliseconds: 500), () {
      if (!mounted || !_down) return;
      _longFired = true;
      _isDoubleTap = false;
      if (widget.haptic) HapticFeedback.mediumImpact();
      HidService.instance.macroKey('${widget.macroId}.long');
    });
  }

  void _release() {
    _holdTimer?.cancel();
    _holdTimer = null;
    final wasLong = _longFired;
    _down = false;
    widget.onUp?.call();
    if (wasLong) return;

    if (_isDoubleTap) {
      _isDoubleTap = false;
      _fire('.double');
      return;
    }
    if (!_doubleEnabled) {
      _fire('');
      return;
    }
    _tapTimer = Timer(const Duration(milliseconds: 250), () {
      _tapTimer = null;
      if (!mounted) return;
      _fire('');
    });
  }

  void _fire(String suffix) {
    if (widget.haptic) HapticFeedback.lightImpact();
    HidService.instance.macroKey('${widget.macroId}$suffix');
  }

  void _cancel() {
    _holdTimer?.cancel();
    _holdTimer = null;
    _tapTimer?.cancel();
    _tapTimer = null;
    _isDoubleTap = false;
    if (_down) {
      _down = false;
      widget.onUp?.call();
    }
  }

  @override
  void dispose() {
    _holdTimer?.cancel();
    _tapTimer?.cancel();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return GestureDetector(
      behavior: HitTestBehavior.opaque,
      onTapDown: (_) => _press(),
      onTapUp: (_) => _release(),
      onTapCancel: _cancel,
      child: widget.child,
    );
  }
}

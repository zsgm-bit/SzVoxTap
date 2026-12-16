import 'package:flutter/services.dart';

import 'app_settings.dart';

/// 屏幕方向与系统栏控制：
///
/// - WIN 模式（默认）：锁定竖屏布局，恢复系统栏。
/// - MAC 模式全屏触控板：进入整屏后仅允许左右横屏，并随重力传感器在
///   landscapeLeft / landscapeRight 之间切换；进入沉浸式全屏隐藏系统栏。
/// - 设置 / 帮助 / 扫码等二级页面：锁定竖屏，恢复系统栏。
class ScreenMode {
  ScreenMode._();

  static bool _attached = false;
  static bool _padVisible = false;
  static int _overlayDepth = 0;
  static bool _macFullscreen = false;

  static bool get macFullscreen => _macFullscreen;

  /// 跟随 AppSettings：模式切换（MAC <-> WIN）时自动重新应用方向。
  static void attach() {
    if (_attached) return;
    _attached = true;
    AppSettings.instance.addListener(_onSettingsChanged);
  }

  static void _onSettingsChanged() {
    apply();
  }

  /// PadPage 挂载/卸载时调用（启动页期间为 false）。
  static void setPadVisible(bool visible) {
    _padVisible = visible;
    apply();
  }

  /// 设置 / 帮助 / 扫码页 push 时调用：弹层期间恢复竖屏。
  static void pushOverlay() {
    _overlayDepth++;
    apply();
  }

  /// 弹层页面 dispose 时调用。
  static void popOverlay() {
    if (_overlayDepth > 0) _overlayDepth--;
    apply();
  }

  static Future<void> apply() async {
    final mac = AppSettings.instance.platformMode == 'mac';
    final full = mac && _padVisible && _overlayDepth == 0;
    _macFullscreen = full;
    try {
      if (full) {
        await SystemChrome.setPreferredOrientations(const [
          DeviceOrientation.landscapeLeft,
          DeviceOrientation.landscapeRight,
        ]);
        await SystemChrome.setEnabledSystemUIMode(SystemUiMode.immersiveSticky);
      } else {
        await SystemChrome.setPreferredOrientations(const [
          DeviceOrientation.portraitUp,
        ]);
        await SystemChrome.setEnabledSystemUIMode(SystemUiMode.edgeToEdge);
      }
    } catch (_) {
      // 单元测试 / 非 Android 环境下平台通道可能不可用
    }
  }

  /// 从后台回到前台时重申当前方向与沉浸式状态。
  static Future<void> reapply() => apply();
}

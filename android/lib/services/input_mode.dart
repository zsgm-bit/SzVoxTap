import 'dart:async';
import 'dart:convert';

import 'package:flutter/foundation.dart';

import 'air_mouse.dart';
import 'app_settings.dart';
import 'hid_service.dart';
import 'native_bridge.dart';

/// 手机端指针输入的唯一模式真源。
///
/// 触控与飞鼠硬互斥：任何时刻只有一种模式能发出指针/滚动位移；
/// `off` 只停指针输入，按键、语音、文字照常可用（HID 是基础服务，不整体关闭）。
enum InputMode { touchpad, airmouse, off }

/// 全局唯一的输入模式控制器。
///
/// UI 只看这里的 [mode]，不再各自读 `AirMouse.active` 判断「飞鼠是否激活」。
/// [AirMouse.start]/[AirMouse.stop] 保持底层语义，由本控制器或测试直接调用，
/// 它们不会反向调用控制器，避免递归。
class InputModeController extends ChangeNotifier {
  InputModeController._() {
    AppSettings.instance.addListener(_onSettingsChanged);
  }
  static final InputModeController instance = InputModeController._();

  /// MAC 模式下禁用飞鼠（减少干扰）：任何入口请求飞鼠都回落到触控板。
  static bool get airMouseAllowed =>
      AppSettings.instance.platformMode != 'mac';

  void _onSettingsChanged() {
    if (!airMouseAllowed && _mode == InputMode.airmouse) {
      select(InputMode.touchpad);
    }
  }

  /// 弱网暂停后手动恢复的冷却时长。
  static const resumeCooldown = Duration(seconds: 10);

  InputMode _mode = InputMode.touchpad;
  InputMode get mode => _mode;

  bool _pointerPaused = false;
  bool get pointerPaused => _pointerPaused;

  /// 暂停原因（弱网等级 / 断链等），供界面横幅展示。
  String? _weakReason;
  String? get weakReason => _weakReason;

  /// 恢复冷却起点：暂停瞬间与成功恢复时都会更新。
  ///
  /// 暴露出来是为了让横幅算剩余秒数，也让单测可以不靠真实等待 10 秒。
  DateTime lastResumeAt = DateTime.fromMillisecondsSinceEpoch(0);

  /// 冷却剩余时间；未暂停时为 0。
  Duration get cooldownRemaining {
    if (!_pointerPaused) return Duration.zero;
    final left = resumeCooldown - DateTime.now().difference(lastResumeAt);
    return left > Duration.zero ? left : Duration.zero;
  }

  bool get canResume => !_pointerPaused || cooldownRemaining == Duration.zero;

  /// 选择模式；与当前模式相同时不重复通知电脑端，但会补齐底层状态。
  void select(InputMode next) {
    if (next == InputMode.airmouse && !airMouseAllowed) {
      next = InputMode.touchpad;
    }
    if (_mode == InputMode.airmouse && next != InputMode.airmouse) {
      // stop() 内部会清掉滤波余量/武装状态，是离开飞鼠的统一收尾。
      AirMouse.instance.disarm();
      AirMouse.instance.stop();
    }
    final changed = _mode != next;
    _mode = next;
    _ensureUnderlying(next);
    if (changed) unawaited(_notifyMode());
    notifyListeners();
  }

  /// 飞鼠胶囊/开关统一入口：开 ↔ 关（关即回到触控）。
  void toggleAirMouse() {
    if (!airMouseAllowed) {
      if (_mode != InputMode.touchpad) select(InputMode.touchpad);
      return;
    }
    select(
      _mode == InputMode.airmouse ? InputMode.touchpad : InputMode.airmouse,
    );
  }

  /// 暂停指针输出；重复调用不会刷新冷却起点，避免弱网期间永远无法恢复。
  void pausePointer(String reason) {
    final wasPaused = _pointerPaused;
    _pointerPaused = true;
    final changedReason = _weakReason != reason;
    _weakReason = reason;
    if (!wasPaused) {
      lastResumeAt = DateTime.now();
      // 清掉已攒下的亚像素/滤波余量，暂停期间不会「憋一段位移」后突然吐出。
      AirMouse.instance.disarm();
      HidService.instance.resetPointerRemainder();
    }
    if (!wasPaused || changedReason) notifyListeners();
  }

  /// 尝试恢复指针；冷却中返回 false，成功返回 true。
  bool resumePointer() => _resume(force: false);

  /// 链路质量/连接自动恢复后调用：不受 10 秒手动恢复冷却限制，
  /// 弱网/断连恢复后立即恢复指针，不需要用户手动确认。
  bool autoResumePointer() => _resume(force: true);

  bool _resume({required bool force}) {
    if (!_pointerPaused) return true;
    if (!force && cooldownRemaining > Duration.zero) return false;
    _pointerPaused = false;
    _weakReason = null;
    lastResumeAt = DateTime.now();
    // 暂停期间攒下的位移已被丢弃；从新的 ps/累计基线开始，避免电脑端把
    // 恢复后的第一帧当成丢包缺口而 resync 出错。
    NativeBridge.instance.resetPointerFrame();
    notifyListeners();
    // 必须同步电脑端：否则手机已经恢复发指针包，PC 的 InputSession 仍在拒绝。
    unawaited(_notifyPointerResume(force: force));
    return true;
  }

  Future<void> _notifyPointerResume({bool force = false}) async {
    try {
      await NativeBridge.instance.ctrlSend(
        jsonEncode({
          'cmd': 'link.resume',
          'reason': force ? '自动恢复' : '用户手动恢复',
          // 自动恢复不受冷却限制，同步告知电脑端直接放行
          if (force) 'force': true,
        }),
      );
    } catch (_) {
      // 断链时通知失败无妨：重连后 TransportService 会重新同步状态。
    }
  }

  /// 指针类输入是否允许发出。
  ///
  /// 按键/宏/语音/文字不走这个闸门——弱网横幅承诺「仅保留按键/语音/文字」。
  bool canSendPointer({required InputMode source}) {
    if (_pointerPaused) return false;
    if (source == InputMode.off || _mode == InputMode.off) return false;
    if (source == InputMode.airmouse && !airMouseAllowed) return false;
    return _mode == source;
  }

  /// 重连后把当前模式重新告知电脑端（电脑端重启会丢掉旧状态）。
  Future<void> notifyCurrentMode() => _notifyMode();

  void _ensureUnderlying(InputMode mode) {
    switch (mode) {
      case InputMode.airmouse:
        if (airMouseAllowed && !AirMouse.instance.active) {
          AirMouse.instance.start();
        }
        break;
      case InputMode.touchpad:
        final hid = HidService.instance;
        if (!hid.enabled) unawaited(hid.setEnabled(true));
        hid.resetPointerRemainder();
        break;
      case InputMode.off:
        HidService.instance.resetPointerRemainder();
        break;
    }
  }

  Future<void> _notifyMode() async {
    final mode = _mode.name;
    // 原生侧记住模式，给 hid.move/scroll/gesture 的 JSON 加 `m` 字段。
    try {
      await NativeBridge.instance.inputMode(mode);
    } catch (_) {}
    // 电脑端也需要知道当前模式，纯蓝牙时发送失败就忽略。
    try {
      await NativeBridge.instance.ctrlSend(
        jsonEncode({'cmd': 'input.mode', 'mode': mode}),
      );
    } catch (_) {}
  }
}

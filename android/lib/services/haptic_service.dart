import 'package:flutter/services.dart';

import 'app_settings.dart';
import 'native_bridge.dart';

/// 一次触感反馈的波形描述。
class HapticPattern {
  const HapticPattern({
    required this.useSystem,
    required this.durations,
    required this.amplitudes,
  });

  /// true：完全交给系统默认触感（Flutter HapticFeedback，跟随系统开关与手感）
  final bool useSystem;

  /// 每段振动/停顿的时长（毫秒）
  final List<int> durations;

  /// 每段时长对应的幅度：0~255，0 表示静音间隔，-1 表示系统默认幅度
  final List<int> amplitudes;
}

/// 触控板触控震动反馈。
///
/// 强度与节奏默认都是「系统」（走系统默认触感）；用户在设置里选择自定义
/// 强度或节奏后，通过原生振动器按所选幅度与节拍（可双击/长震等多段波形）反馈。
class HapticService {
  HapticService._();

  static final HapticService instance = HapticService._();

  static const Map<String, int> _levelAmplitude = {
    'light': 64,
    'medium': 140,
    'strong': 255,
  };

  static const Map<String, List<int>> _rhythmTimings = {
    'short': [8],
    'standard': [18],
    'double': [12, 55, 12],
    'long': [42],
  };

  /// 把设置里的强度 / 节奏映射为具体波形（也便于纯逻辑单测）。
  static HapticPattern patternFor(String level, String rhythm) {
    final lvl = _levelAmplitude.containsKey(level) ? level : 'system';
    final rhy = _rhythmTimings.containsKey(rhythm) ? rhythm : 'system';
    if (lvl == 'system' && rhy == 'system') {
      return const HapticPattern(
        useSystem: true,
        durations: <int>[],
        amplitudes: <int>[],
      );
    }
    // 强度选择系统时传 -1，由系统决定幅度；节奏选择系统时按一次标准短促轻点。
    final amp = _levelAmplitude[lvl] ?? -1;
    final timings = _rhythmTimings[rhy] ?? const <int>[16];
    final amps = rhy == 'double' ? <int>[amp, 0, amp] : <int>[amp];
    return HapticPattern(
      useSystem: false,
      durations: timings,
      amplitudes: amps,
    );
  }

  /// 触发一次触控板震动反馈（设置里关闭「触感反馈」时不震动）。
  Future<void> feedback() async {
    final s = AppSettings.instance;
    if (!s.hapticEnabled) return;
    final pattern = patternFor(s.hapticLevel, s.hapticRhythm);
    if (pattern.useSystem) {
      await _systemFeedback();
      return;
    }
    try {
      final ok = await NativeBridge.instance.haptic(
        durations: pattern.durations,
        amplitudes: pattern.amplitudes,
      );
      if (!ok) await _systemFeedback();
    } catch (_) {
      await _systemFeedback();
    }
  }

  /// 链路状态专用反馈：只覆盖三个瞬间，弱网程度变化不追加震动
  ///（避免干扰空中鼠标操作）。
  /// - enterWeak：进入弱网 ~20ms 轻震
  /// - disconnected：进入断连 ~80ms
  /// - recovered：恢复确认完成 ~15ms
  static const Map<String, int> linkDurations = {
    'enterWeak': 20,
    'disconnected': 80,
    'recovered': 15,
  };

  Future<void> linkFeedback(String event) async {
    final s = AppSettings.instance;
    if (!s.hapticEnabled) return;
    final ms = linkDurations[event];
    if (ms == null) return;
    try {
      final ok = await NativeBridge.instance.haptic(
        durations: <int>[ms],
        amplitudes: <int>[event == 'disconnected' ? 200 : 90],
      );
      if (!ok) await _systemFeedback();
    } catch (_) {
      await _systemFeedback();
    }
  }

  /// 系统默认触感（跟随系统触感反馈开关与厂商手感）。
  Future<void> _systemFeedback() async {
    try {
      await HapticFeedback.lightImpact();
    } catch (_) {}
  }
}

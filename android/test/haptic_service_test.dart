import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:szvoxtap_app/services/app_settings.dart';
import 'package:szvoxtap_app/services/haptic_service.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  test('波形映射：默认跟随系统，自定义强度/节奏生成分段波形', () {
    final sys = HapticService.patternFor('system', 'system');
    expect(sys.useSystem, isTrue);
    expect(sys.durations, isEmpty);

    final light = HapticService.patternFor('light', 'short');
    expect(light.useSystem, isFalse);
    expect(light.durations, [8]);
    expect(light.amplitudes, [64]);

    final doubleTap = HapticService.patternFor('strong', 'double');
    expect(doubleTap.durations, [12, 55, 12]);
    expect(doubleTap.amplitudes, [255, 0, 255]);

    // 强度跟随系统（-1=系统默认幅度）+ 自定义双击节奏
    final sysLevel = HapticService.patternFor('system', 'double');
    expect(sysLevel.useSystem, isFalse);
    expect(sysLevel.durations, [12, 55, 12]);
    expect(sysLevel.amplitudes, [-1, 0, -1]);

    // 节奏跟随系统 + 自定义强度 → 标准短促轻点
    final sysRhythm = HapticService.patternFor('medium', 'system');
    expect(sysRhythm.useSystem, isFalse);
    expect(sysRhythm.durations, [16]);
    expect(sysRhythm.amplitudes, [140]);

    final long = HapticService.patternFor('strong', 'long');
    expect(long.durations, [42]);
    expect(long.amplitudes, [255]);

    // 非法值回落系统默认
    final fallback = HapticService.patternFor('bogus', 'bogus');
    expect(fallback.useSystem, isTrue);
  });

  test('feedback：默认走系统触感，自定义走原生波形，关闭时均不触发', () async {
    final channel = const MethodChannel('szvoxtap/native');
    final messenger =
        TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
    final nativeCalls = <MethodCall>[];
    final platformCalls = <MethodCall>[];
    messenger.setMockMethodCallHandler(channel, (call) async {
      nativeCalls.add(call);
      return true;
    });
    messenger.setMockMethodCallHandler(SystemChannels.platform, (call) async {
      if (call.method == 'HapticFeedback.vibrate') platformCalls.add(call);
      return null;
    });

    addTearDown(() {
      messenger.setMockMethodCallHandler(channel, null);
      messenger.setMockMethodCallHandler(SystemChannels.platform, null);
    });

    SharedPreferences.setMockInitialValues({});
    final s = AppSettings.instance;
    await s.load();

    await HapticService.instance.feedback();
    expect(platformCalls, hasLength(1));
    expect(nativeCalls, isEmpty);

    await s.setHapticLevel('strong');
    await s.setHapticRhythm('double');
    platformCalls.clear();
    await HapticService.instance.feedback();
    expect(nativeCalls, hasLength(1));
    expect(nativeCalls.single.method, 'haptic');
    expect(nativeCalls.single.arguments['durations'], [12, 55, 12]);
    expect(nativeCalls.single.arguments['amplitudes'], [255, 0, 255]);
    expect(platformCalls, isEmpty);

    await s.setHapticEnabled(false);
    nativeCalls.clear();
    await HapticService.instance.feedback();
    expect(nativeCalls, isEmpty);
    expect(platformCalls, isEmpty);
  });
}

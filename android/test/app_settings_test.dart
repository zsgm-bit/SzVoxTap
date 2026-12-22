import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:szvoxtap_app/services/app_settings.dart';
import 'package:szvoxtap_app/services/audio_service.dart';
import 'package:szvoxtap_app/services/screen_mode.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  Future<AppSettings> freshSettings() async {
    SharedPreferences.setMockInitialValues({});
    final s = AppSettings.instance;
    await s.load();
    return s;
  }

  test('默认值：WIN 竖屏模式、显示轨迹开启、调试模式关闭、长按查词、四指/五指动作、三指中键、胶囊与左右侧键', () async {
    final s = await freshSettings();
    expect(s.platformMode, 'win');
    expect(s.showTrail, isTrue);
    expect(s.debugMode, isFalse);
    expect(s.longPressAction, 'lookup');
    expect(s.longPressMs, AppSettings.longPressDefaultMs);
    expect(s.longPressMs, greaterThanOrEqualTo(1000));
    expect(s.bootHidEnabled, isTrue);
    expect(s.bootTouchpadEnabled, isTrue);
    expect(s.bootAirMouseEnabled, isFalse);
    expect(s.threeFingerClick, 'middle');
    expect(s.threeFingerDrag, isFalse);
    expect(s.fourLeftAction, 'space_left');
    expect(s.fourRightAction, 'space_right');
    expect(s.fourUpAction, 'off');
    expect(s.fourDownAction, 'show_desktop');
    expect(s.fiveTapAction, 'voice');
    expect(s.fiveDoubleTapAction, 'voice_always_on');
    expect(s.fivePinchAction, 'launchpad');
    expect(s.fiveSpreadAction, 'show_desktop');
    expect(s.macCapsuleVisible, isTrue);
    expect(s.macCapsuleOpacity, closeTo(0.85, 0.001));
    expect(s.leftSideKeys.map((e) => e.action).toList(), [
      'home',
      'custom1',
      'space',
    ]);
    expect(s.rightSideKeys.map((e) => e.action).toList(), [
      'esc',
      'custom2',
      'tab',
    ]);
    expect(s.leftSideKeys.every((e) => e.enabled), isTrue);
    expect(s.rightSideKeys.every((e) => e.enabled), isTrue);
    // 触感反馈与震动强度/节奏默认跟随系统设置
    expect(s.hapticEnabled, isTrue);
    expect(s.hapticLevel, 'system');
    expect(s.hapticRhythm, 'system');
  });

  test('四指/五指/长按动作/胶囊/侧键修改后持久化', () async {
    final s = await freshSettings();
    await s.setFourAction('left', 'mission_control');
    await s.setFourAction('up', 'show_desktop');
    await s.setFiveAction('tap', 'off');
    await s.setFiveAction('double', 'lookup');
    await s.setFiveAction('pinch', 'voice_always_on');
    await s.setFiveAction('spread', 'voice');
    await s.setMacCapsuleVisible(false);
    await s.setMacCapsuleOpacity(0.4);
    await s.setLongPressAction('right');
    await s.setShowTrail(false);
    await s.setDebugMode(true);
    await s.setPlatformMode('mac');
    await s.setSideKey('left', 1, enabled: false);
    await s.setSideKey('left', 2, action: 'custom3');
    // 非法动作被忽略，保持原值
    await s.setSideKey('right', 0, action: 'not-exist');
    await s.setSideKey('right', 1, action: 'volumeup');
    await s.setSideKey('right', 2, enabled: false);

    // 重新从 SharedPreferences 加载，验证真正落盘
    await s.load();
    expect(s.fourLeftAction, 'mission_control');
    expect(s.fourRightAction, 'space_right');
    expect(s.fourUpAction, 'show_desktop');
    expect(s.fourDownAction, 'show_desktop');
    expect(s.fiveTapAction, 'off');
    expect(s.fiveDoubleTapAction, 'lookup');
    expect(s.fivePinchAction, 'voice_always_on');
    expect(s.fiveSpreadAction, 'voice');
    expect(s.macCapsuleVisible, isFalse);
    expect(s.macCapsuleOpacity, closeTo(0.4, 0.001));
    expect(s.longPressAction, 'right');
    expect(s.showTrail, isFalse);
    expect(s.debugMode, isTrue);
    expect(s.platformMode, 'mac');

    expect(s.leftSideKeys[0].action, 'home');
    expect(s.leftSideKeys[1].enabled, isFalse);
    expect(s.leftSideKeys[1].action, 'custom1');
    expect(s.leftSideKeys[2].action, 'custom3');
    expect(s.rightSideKeys[0].action, 'esc');
    expect(s.rightSideKeys[1].action, 'volumeup');
    expect(s.rightSideKeys[2].enabled, isFalse);
  });

  test('触感反馈强度与节奏：修改持久化、非法值忽略、重新加载保持', () async {
    final s = await freshSettings();
    await s.setHapticLevel('strong');
    await s.setHapticRhythm('double');
    await s.setHapticLevel('not-a-level');
    await s.setHapticRhythm('not-a-rhythm');
    await s.load();
    expect(s.hapticLevel, 'strong');
    expect(s.hapticRhythm, 'double');

    await s.setHapticLevel('system');
    await s.setHapticRhythm('system');
    await s.setHapticEnabled(false);
    await s.load();
    expect(s.hapticLevel, 'system');
    expect(s.hapticRhythm, 'system');
    expect(s.hapticEnabled, isFalse);
  });

  test('电脑端下发的 MAC 侧键配置：合法写入并持久化，非法忽略', () async {
    final s = await freshSettings();
    await s.setSideKeys({
      'left': [
        {'enabled': true, 'action': 'custom3'},
        {'enabled': false, 'action': 'volumeup'},
        {'action': 'tab'},
      ],
      'right': [
        {'enabled': true, 'action': 'home'},
        {'enabled': false, 'action': 'space'},
        {'enabled': true, 'action': 'esc'},
      ],
    });
    expect(s.leftSideKeys.map((e) => e.action).toList(), [
      'custom3',
      'volumeup',
      'tab',
    ]);
    expect(s.leftSideKeys[1].enabled, isFalse);
    expect(s.leftSideKeys[2].enabled, isTrue, reason: '缺省 enabled 视为开启');
    expect(s.rightSideKeys.map((e) => e.action).toList(), [
      'home',
      'space',
      'esc',
    ]);
    expect(s.rightSideKeys[1].enabled, isFalse);

    await s.load();
    expect(s.leftSideKeys.map((e) => e.action).toList(), [
      'custom3',
      'volumeup',
      'tab',
    ]);
    expect(s.leftSideKeys[1].enabled, isFalse);
    expect(s.rightSideKeys.map((e) => e.action).toList(), [
      'home',
      'space',
      'esc',
    ]);

    // 两边都非法：整包忽略，保持原值
    await s.setSideKeys({
      'left': [
        {'action': 'home'},
        {'action': 'home'},
      ],
      'right': [
        {'action': 'not-exist'},
        {'action': 'home'},
        {'action': 'home'},
      ],
    });
    expect(s.leftSideKeys[0].action, 'custom3');
    expect(s.rightSideKeys[0].action, 'home');

    // 只有左边合法：只更新左边，右边保持
    await s.setSideKeys({
      'left': [
        {'action': 'home'},
        {'action': 'esc'},
        {'action': 'tab'},
      ],
      'right': 'bad',
    });
    expect(s.leftSideKeys.map((e) => e.action).toList(), [
      'home',
      'esc',
      'tab',
    ]);
    expect(s.rightSideKeys[0].action, 'home');
  });

  test('侧键可选动作都在电脑端按键映射内', () {
    final ids = AppSettings.sideKeyActions.map((e) => e.$1).toSet();
    expect(ids.length, AppSettings.sideKeyActions.length);
    for (final id in ids) {
      expect(AppSettings.sideKeyLabel(id), isNot(id));
    }
    for (final slot in [
      ...AppSettings.defaultLeftSideKeys,
      ...AppSettings.defaultRightSideKeys,
    ]) {
      expect(ids.contains(slot.action), isTrue);
    }
  });

  test('电脑端全字段 profile：逐字段应用并持久化', () async {
    final s = await freshSettings();
    await s.applyRemoteProfile({
      'platformMode': 'mac',
      'scrollSpeed': 1.8,
      'multiFingerGestures': false,
      'threeFingerDrag': true,
      'pinchZoom': false,
      'rotateEnabled': false,
      'hapticEnabled': false,
      'hapticLevel': 'strong',
      'hapticRhythm': 'double',
      'edgeFilter': false,
      'palmRejection': false,
      'pressureClick': true,
      'longPressMs': 800,
      'longPressAction': 'right',
      'twoFingerClick': 'middle',
      'threeFingerClick': 'off',
      'fourLeftAction': 'launchpad',
      'fiveDoubleTapAction': 'off',
      'macCapsuleVisible': false,
      'macCapsuleOpacity': 0.4,
      'airmouse': {
        'sensitivity': 3.5,
        'smoothing': 0.4,
        'invertY': true,
        'arrowColor': 0xFF112233,
        'arrowSize': 30,
      },
      'sideKeys': {
        'left': [
          {'enabled': true, 'action': 'home'},
          {'enabled': false, 'action': 'custom1'},
          {'enabled': true, 'action': 'space'},
        ],
      },
      'doubleKeys': ['custom1'],
      'labels': {'custom1': 'F4'},
    });

    expect(s.platformMode, 'mac');
    expect(s.scrollSpeed, closeTo(1.8, 0.001));
    expect(s.multiFingerGestures, isFalse);
    expect(s.threeFingerDrag, isTrue);
    expect(s.pinchZoom, isFalse);
    expect(s.rotateEnabled, isFalse);
    expect(s.hapticEnabled, isFalse);
    expect(s.hapticLevel, 'strong');
    expect(s.hapticRhythm, 'double');
    expect(s.edgeFilter, isFalse);
    expect(s.palmRejection, isFalse);
    expect(s.pressureClick, isTrue);
    expect(s.longPressMs, 800);
    expect(s.longPressAction, 'right');
    expect(s.twoFingerClick, 'middle');
    expect(s.threeFingerClick, 'off');
    expect(s.fourLeftAction, 'launchpad');
    expect(s.fiveDoubleTapAction, 'off');
    expect(s.macCapsuleVisible, isFalse);
    expect(s.macCapsuleOpacity, closeTo(0.4, 0.001));
    expect(s.airSensitivity, closeTo(3.5, 0.001));
    expect(s.airSmoothing, closeTo(0.4, 0.001));
    expect(s.airInvertY, isTrue);
    expect(s.airArrowColor, 0xFF112233);
    expect(s.airArrowSize, 30);
    expect(s.leftSideKeys[1].enabled, isFalse);
    expect(s.doubleKeys, {'custom1'});
    expect(s.keyLabel('custom1'), 'F4');

    await s.load();
    expect(s.platformMode, 'mac');
    expect(s.scrollSpeed, closeTo(1.8, 0.001));
    expect(s.airSensitivity, closeTo(3.5, 0.001));
    expect(s.hapticLevel, 'strong');
    expect(s.keyLabel('custom1'), 'F4');
  });

  test('四组 DPI 默认互不相同，按平台生效、可分别修改并持久化', () async {
    final s = await freshSettings();
    expect(AppSettings.dpiMin, 100);
    expect(AppSettings.dpiMax, 1000);
    expect(AppSettings.dpiStep, 50);
    expect(s.touchpadDpiWin, 500);
    expect(s.touchpadDpiMac, 400);
    expect(s.airDpiWin, 500);
    expect(s.airDpiMac, 450);
    expect(s.platformMode, 'win');
    expect(s.touchpadDpi, 500);
    expect(s.airDpi, 500);
    expect(s.touchpadSensitivity, closeTo(2.5, 0.001));
    expect(s.airSensitivity, closeTo(2.5, 0.001));

    await s.setAirDpiWin(950);
    await s.setAirDpiMac(900);
    await s.setTouchpadDpiWin(650);
    await s.setTouchpadDpiMac(450);
    // 越界/非 50 步进值自动归一化到 100~1000、50 步进
    await s.setAirDpiWin(12345);
    await s.setTouchpadDpiMac(10);
    await s.load();
    expect(s.airDpiWin, 1000);
    expect(s.airDpiMac, 900);
    expect(s.touchpadDpiWin, 650);
    expect(s.touchpadDpiMac, 100);

    await s.setPlatformMode('mac');
    expect(s.touchpadDpi, 100);
    expect(s.touchpadSensitivity, closeTo(0.5, 0.001));
    expect(s.airDpi, 900);
    expect(s.airSensitivity, closeTo(4.5, 0.001));

    await s.setPlatformMode('win');
    expect(s.touchpadDpi, 650);
    expect(s.airDpi, 1000);
    await s.setPlatformMode('win');
  });

  test('旧版单一 air.sensitivity 仅在新 DPI 键缺失时迁移到双模式', () async {
    SharedPreferences.setMockInitialValues({'air.sensitivity': 3.2});
    final s = AppSettings.instance;
    await s.load();
    expect(s.airDpiWin, 650);
    expect(s.airDpiMac, 650);
    expect(s.airSensitivity, closeTo(3.25, 0.001));
    expect(s.touchpadDpiWin, 500);
    expect(s.touchpadDpiMac, 400);

    SharedPreferences.setMockInitialValues({
      'air.sensitivity': 3.2,
      'air.dpiWin': 850,
      'air.dpiMac': 550,
    });
    await s.load();
    expect(s.airDpiWin, 850);
    expect(s.airDpiMac, 550);
  });

  test('电脑端 profile 的四组 DPI 优先于旧 sensitivity / airSensitivity', () async {
    final s = await freshSettings();
    await s.applyRemoteProfile({
      'platformMode': 'mac',
      'touchpadDpiWin': 650,
      'touchpad_dpi_mac': 450,
      'airDpiWin': 950,
      'airmouse': {'dpiMac': 750, 'sensitivity': 4.9},
      'sensitivity': 2.5,
      'airSensitivity': 2.6,
    });
    expect(s.touchpadDpiWin, 650);
    expect(s.touchpadDpiMac, 450);
    expect(s.airDpiWin, 950);
    expect(s.airDpiMac, 750);
    expect(s.touchpadDpi, 450);
    expect(s.airDpi, 750);
    await s.setPlatformMode('win');
  });

  test('屏幕方向策略：默认竖屏，仅 MAC 全屏横屏，WIN 与弹层恢复竖屏', () async {
    final s = await freshSettings();
    ScreenMode.attach();
    ScreenMode.setPadVisible(false);
    expect(ScreenMode.macFullscreen, isFalse);

    // 默认 WIN + 主页面 = 保持竖屏
    ScreenMode.setPadVisible(true);
    expect(ScreenMode.macFullscreen, isFalse);

    // 手动切到 MAC + 主页面 = 全屏横屏
    await s.setPlatformMode('mac');
    expect(ScreenMode.macFullscreen, isTrue);

    // 设置/帮助等二级页面弹出 → 竖屏
    ScreenMode.pushOverlay();
    expect(ScreenMode.macFullscreen, isFalse);
    ScreenMode.popOverlay();
    expect(ScreenMode.macFullscreen, isTrue);

    // 切换 WIN → 竖屏布局；切回 MAC → 横屏
    await s.setPlatformMode('win');
    expect(ScreenMode.macFullscreen, isFalse);
    await s.setPlatformMode('mac');
    expect(ScreenMode.macFullscreen, isTrue);

    // 退出主页面后（如启动页）保持竖屏
    ScreenMode.setPadVisible(false);
    expect(ScreenMode.macFullscreen, isFalse);
    await s.setPlatformMode('win');
    await s.load();
    expect(s.platformMode, 'win');
  });

  test('启动默认项与长按阈值：默认值、钳制范围与落盘', () async {
    final s = await freshSettings();
    expect(s.bootHidEnabled, isTrue);
    expect(s.bootTouchpadEnabled, isTrue);
    expect(s.bootAirMouseEnabled, isFalse);
    expect(s.longPressMs, greaterThanOrEqualTo(1000));

    await s.setBootHidEnabled(false);
    await s.setBootTouchpadEnabled(false);
    await s.setBootAirMouseEnabled(true);
    await s.setLongPressMs(100);
    expect(s.longPressMs, AppSettings.longPressMinMs);
    await s.setLongPressMs(9999);
    expect(s.longPressMs, AppSettings.longPressMaxMs);
    await s.setLongPressMs(1150);
    expect(s.longPressMs, 1200, reason: '按 100ms 步进取整');

    await s.load();
    expect(s.bootHidEnabled, isFalse);
    expect(s.bootTouchpadEnabled, isFalse);
    expect(s.bootAirMouseEnabled, isTrue);
    expect(s.longPressMs, 1200);
  });

  test('电脑端 profile 可下发启动默认项', () async {
    final s = await freshSettings();
    await s.applyRemoteProfile({
      'bootHidEnabled': false,
      'bootTouchpadEnabled': false,
      'boot_air_mouse_enabled': true,
      'longPressMs': 1500,
    });
    expect(s.bootHidEnabled, isFalse);
    expect(s.bootTouchpadEnabled, isFalse);
    expect(s.bootAirMouseEnabled, isTrue);
    expect(s.longPressMs, 1500);
  });

  test('语音模式持久化：默认音频流（模式 4），切到模式 1 后重启仍保持', () async {
    final s = await freshSettings();
    expect(s.voiceMode, 4); // 默认音频流直传

    await s.setVoiceMode(1); // 用户切到「模式 1 · 输入法手动发送」
    expect(s.voiceMode, 1);

    await s.load(); // 模拟重启后重新加载
    expect(s.voiceMode, 1);

    await s.setVoiceMode(4);
    await s.load();
    expect(s.voiceMode, 4);
  });

  test('语音模式编号顺序：1 手动 / 2 自动 / 3 本地识别 / 4 音频流', () {
    expect(VoiceMode.systemText.id, 1);
    expect(VoiceMode.imeAutoSend.id, 2);
    expect(VoiceMode.localAsr.id, 3);
    expect(VoiceMode.audioStream.id, 4);
    expect(VoiceMode.values.map((e) => e.id).toList(), [1, 2, 3, 4]);
    expect(VoiceMode.fromId(1), VoiceMode.systemText);
    expect(VoiceMode.fromId(2), VoiceMode.imeAutoSend);
    expect(VoiceMode.fromId(3), VoiceMode.localAsr);
    expect(VoiceMode.fromId(4), VoiceMode.audioStream);
    expect(VoiceMode.fromId(2).title, '模式 2 · 输入法自动发送');
    expect(VoiceMode.fromId(3).title, '模式 3 · 手机本地识别');
    expect(VoiceMode.fromId(4).title, '模式 4 · 音频流直传');
  });

  test('语音模式 2「输入法自动发送」是独立模式并持久化', () async {
    final s = await freshSettings();
    await s.setVoiceMode(2);
    expect(s.voiceMode, 2);
    await s.load();
    expect(s.voiceMode, 2);

    final auto = VoiceMode.fromId(2);
    final manual = VoiceMode.fromId(1);
    final stream = VoiceMode.fromId(4);
    expect(auto, VoiceMode.imeAutoSend);
    expect(auto.id, 2);
    expect(auto.available, isTrue);
    expect(auto.isImeText, isTrue);
    expect(manual.isImeText, isTrue);
    expect(stream.isImeText, isFalse);
    // 模式 1 与模式 2 是两个独立模式（id / 标题都不同）
    expect(auto.id, isNot(manual.id));
    expect(auto.title, isNot(manual.title));
    expect(auto.title, contains('自动发送'));
  });

  test('旧版语音模式编号一次性迁移：旧 4→2、旧 2→3、旧 3→4', () async {
    final s = AppSettings.instance;
    for (final entry in {4: 2, 2: 3, 3: 4, 1: 1}.entries) {
      SharedPreferences.setMockInitialValues({'voice.mode': entry.key});
      await s.load();
      expect(
        s.voiceMode,
        entry.value,
        reason: '旧 ${entry.key} 应迁移为 ${entry.value}',
      );
      final sp = await SharedPreferences.getInstance();
      expect(sp.getInt('voice.mode'), entry.value);
      expect(sp.getBool('voice.mode.orderV2'), isTrue);
    }
    // 迁移完成后用户再手动改回，不再被迁移覆盖
    SharedPreferences.setMockInitialValues({
      'voice.mode': 4,
      'voice.mode.orderV2': true,
    });
    await s.load();
    expect(s.voiceMode, 4);
  });

  test('MAC Fn 自定义键：默认多个按键、可增删、至少保留一个且持久化', () async {
    final s = await freshSettings();
    expect(s.macFnKeys, AppSettings.defaultMacFnKeys);
    expect(s.macFnKeys.length, greaterThan(1));
    expect(s.macFnKeys.contains('custom1'), isTrue); // 默认 F4 位

    // 键面名：电脑端自定义名称优先，否则默认名
    expect(AppSettings.macFnKeyLabel('custom1'), 'F4');
    expect(AppSettings.macFnKeyLabel('f5'), 'F5');
    expect(AppSettings.macFnKeyLabel('custom1', {'custom1': 'F9'}), 'F9');

    await s.toggleMacFnKey('custom1');
    expect(s.macFnKeys.contains('custom1'), isFalse);
    await s.load();
    expect(s.macFnKeys.contains('custom1'), isFalse);
    expect(s.macFnKeys.contains('f5'), isTrue);

    await s.toggleMacFnKey('f1');
    expect(s.macFnKeys.contains('f1'), isTrue);

    // 非法键被忽略
    await s.setMacFnKeys(['bad-key', 'f2', 'f2']);
    expect(s.macFnKeys, ['f2']);
    // 至少保留一个：只剩一个时继续移除无效
    await s.toggleMacFnKey('f2');
    expect(s.macFnKeys, ['f2']);
    // setMacFnKeys 传空也不会清空
    await s.setMacFnKeys([]);
    expect(s.macFnKeys, ['f2']);
  });

  test('WIN 触控板高度比例：默认 0.38、拖动后持久化、越界钳制', () async {
    final s = await freshSettings();
    expect(s.padTouchpadRatio, closeTo(0.38, 0.001));

    await s.setPadTouchpadRatio(0.52);
    expect(s.padTouchpadRatio, closeTo(0.52, 0.001));
    await s.load();
    expect(s.padTouchpadRatio, closeTo(0.52, 0.001));

    // 越界值钳制在 0.18 ~ 0.72，避免触控板被拖到完全不可用
    await s.setPadTouchpadRatio(0.01);
    expect(s.padTouchpadRatio, closeTo(0.18, 0.001));
    await s.setPadTouchpadRatio(9.9);
    expect(s.padTouchpadRatio, closeTo(0.72, 0.001));
  });
}

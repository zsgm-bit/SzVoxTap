import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:szvoxtap_app/services/app_settings.dart';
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
    expect(
      s.leftSideKeys.map((e) => e.action).toList(),
      ['home', 'custom1', 'space'],
    );
    expect(
      s.rightSideKeys.map((e) => e.action).toList(),
      ['esc', 'custom2', 'tab'],
    );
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
    expect(
      s.leftSideKeys.map((e) => e.action).toList(),
      ['custom3', 'volumeup', 'tab'],
    );
    expect(s.leftSideKeys[1].enabled, isFalse);
    expect(s.leftSideKeys[2].enabled, isTrue, reason: '缺省 enabled 视为开启');
    expect(
      s.rightSideKeys.map((e) => e.action).toList(),
      ['home', 'space', 'esc'],
    );
    expect(s.rightSideKeys[1].enabled, isFalse);

    await s.load();
    expect(
      s.leftSideKeys.map((e) => e.action).toList(),
      ['custom3', 'volumeup', 'tab'],
    );
    expect(s.leftSideKeys[1].enabled, isFalse);
    expect(
      s.rightSideKeys.map((e) => e.action).toList(),
      ['home', 'space', 'esc'],
    );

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
    expect(
      s.leftSideKeys.map((e) => e.action).toList(),
      ['home', 'esc', 'tab'],
    );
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
        'sensitivity': 3.2,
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
    expect(s.airSensitivity, closeTo(3.2, 0.001));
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
    expect(s.airSensitivity, closeTo(3.2, 0.001));
    expect(s.hapticLevel, 'strong');
    expect(s.keyLabel('custom1'), 'F4');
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
}

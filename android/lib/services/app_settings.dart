import 'dart:convert';

import 'package:flutter/foundation.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'debug_log.dart';

/// 项目 GitHub 仓库地址（关于页入口）。
const String kGithubRepoUrl = 'https://github.com/zsgm-bit/SzVoxTap';

/// 本地偏好设置（落盘到 SharedPreferences）。
class AppSettings extends ChangeNotifier {
  AppSettings._();
  static final AppSettings instance = AppSettings._();

  static const _kLongPressMs = 'gesture.longPressMs';
  static const _kBootHid = 'boot.hidEnabled';
  static const _kBootTouchpad = 'boot.touchpadEnabled';
  static const _kBootAirMouse = 'boot.airMouseEnabled';
  // 输入法出字模式（模式 1）：借第三方输入法语音转文字，走 TEXT 包发电脑。
  static const _kVoiceMode = 'voice.mode';

  /// 语音模式编号迁移标记：模式 4→2（输入法自动发送），原 2→3、3→4 顺延。
  static const _kVoiceModeOrderV2 = 'voice.mode.orderV2';
  static const _kImeAutoSend = 'voice.imeAutoSend';
  static const _kImeAutoSendDelay = 'voice.imeAutoSendDelay';
  static const _kTwoFinger = 'gesture.twoFingerClick';
  static const _kThreeFinger = 'gesture.threeFingerClick';
  static const _kLongPressAction = 'gesture.longPressAction';
  static const _kAirSensitivity = 'air.sensitivity';
  static const _kAirDpiWin = 'air.dpiWin';
  static const _kAirDpiMac = 'air.dpiMac';
  static const _kTouchpadDpiWin = 'touchpad.dpiWin';
  static const _kTouchpadDpiMac = 'touchpad.dpiMac';
  static const _kAirSmoothing = 'air.smoothing';
  static const _kAirInvertY = 'air.invertY';
  static const _kAirArrowColor = 'air.arrowColor';
  static const _kAirArrowSize = 'air.arrowSize';
  static const _kShowTrail = 'ui.showTrail';
  static const _kDebugMode = 'ui.debugMode';
  static const _kDebugForward = 'ui.debugForward';
  static const _kPlatformMode = 'touchpad.platformMode';
  static const _kScrollSpeed = 'touchpad.scrollSpeed';
  static const _kMultiFinger = 'touchpad.multiFinger';
  static const _kThreeFingerDrag = 'touchpad.threeFingerDrag';
  static const _kPinchZoom = 'touchpad.pinchZoom';
  static const _kRotate = 'touchpad.rotate';
  static const _kHaptic = 'touchpad.haptic';
  static const _kHapticLevel = 'touchpad.hapticLevel';
  static const _kHapticRhythm = 'touchpad.hapticRhythm';
  static const _kEdgeFilter = 'touchpad.edgeFilter';
  static const _kPalmRejection = 'touchpad.palmRejection';
  static const _kPressureClick = 'touchpad.pressureClick';
  static const _kFourLeft = 'touchpad.fourLeft';
  static const _kFourRight = 'touchpad.fourRight';
  static const _kFourUp = 'touchpad.fourUp';
  static const _kFourDown = 'touchpad.fourDown';
  static const _kFiveTap = 'touchpad.fiveTap';
  static const _kFiveDoubleTap = 'touchpad.fiveDoubleTap';
  static const _kFivePinch = 'touchpad.fivePinch';
  static const _kFiveSpread = 'touchpad.fiveSpread';
  static const _kMacCapsuleVisible = 'ui.macCapsuleVisible';
  static const _kMacCapsuleOpacity = 'ui.macCapsuleOpacity';
  static const _kSideKeys = 'touchpad.sideKeys';
  static const _kMacFnKeys = 'mac.fnKeys';
  static const _kPadTouchpadRatio = 'ui.padTouchpadRatio';

  /// 触控板当前对齐的系统：`win`（竖屏布局，默认）或 `mac`（横屏全屏触控板）。
  String _platformMode = 'win';
  String get platformMode => _platformMode;

  /// 双指滚动速度倍率（0.4 ~ 2.5）
  double _scrollSpeed = 1.0;
  double get scrollSpeed => _scrollSpeed;

  /// 四指 / 五指多指手势总开关
  bool _multiFingerGestures = true;
  bool get multiFingerGestures => _multiFingerGestures;

  /// 三指拖移（默认关闭；关闭时三指上下滑为音量加减）
  bool _threeFingerDrag = false;
  bool get threeFingerDrag => _threeFingerDrag;

  /// 双指捏合缩放 / 旋转
  bool _pinchZoom = true;
  bool get pinchZoom => _pinchZoom;

  bool _rotateEnabled = true;
  bool get rotateEnabled => _rotateEnabled;

  /// 触感反馈、强度与节奏；强度与节奏默认跟随系统设置
  bool _hapticEnabled = true;
  bool get hapticEnabled => _hapticEnabled;

  /// system（默认，跟随系统）/ light / medium / strong
  String _hapticLevel = 'system';
  String get hapticLevel => _hapticLevel;

  /// system（默认，跟随系统）/ short / standard / double / long
  String _hapticRhythm = 'system';
  String get hapticRhythm => _hapticRhythm;

  static const List<String> hapticLevels = [
    'system',
    'light',
    'medium',
    'strong',
  ];
  static const List<String> hapticRhythms = [
    'system',
    'short',
    'standard',
    'double',
    'long',
  ];

  /// 画布边缘防误触 / 手掌大面积触点过滤
  bool _edgeFilter = true;
  bool get edgeFilter => _edgeFilter;

  bool _palmRejection = true;
  bool get palmRejection => _palmRejection;

  /// 压感模拟重按（实验，默认关闭）
  bool _pressureClick = false;
  bool get pressureClick => _pressureClick;

  // ------------------------------------------------------------ 多指手势映射
  String _fourLeftAction = 'space_left';
  String _fourRightAction = 'space_right';
  String _fourUpAction = 'off';
  String _fourDownAction = 'show_desktop';
  String get fourLeftAction => _fourLeftAction;
  String get fourRightAction => _fourRightAction;
  String get fourUpAction => _fourUpAction;
  String get fourDownAction => _fourDownAction;

  String _fiveTapAction = 'voice';
  String _fiveDoubleTapAction = 'voice_always_on';
  String _fivePinchAction = 'launchpad';
  String _fiveSpreadAction = 'show_desktop';
  String get fiveTapAction => _fiveTapAction;
  String get fiveDoubleTapAction => _fiveDoubleTapAction;
  String get fivePinchAction => _fivePinchAction;
  String get fiveSpreadAction => _fiveSpreadAction;

  /// WIN 竖屏布局中触控板占可用高度的比例（拖动分割线可调，默认 0.38）
  double _padTouchpadRatio = 0.38;
  double get padTouchpadRatio => _padTouchpadRatio;

  // ------------------------------------------------------ MAC 全屏胶囊/侧键
  bool _macCapsuleVisible = true;
  double _macCapsuleOpacity = 0.85;
  bool get macCapsuleVisible => _macCapsuleVisible;
  double get macCapsuleOpacity => _macCapsuleOpacity;

  List<SideKeySlot> _leftSideKeys = List<SideKeySlot>.from(defaultLeftSideKeys);
  List<SideKeySlot> _rightSideKeys = List<SideKeySlot>.from(
    defaultRightSideKeys,
  );
  List<SideKeySlot> get leftSideKeys => List.unmodifiable(_leftSideKeys);
  List<SideKeySlot> get rightSideKeys => List.unmodifiable(_rightSideKeys);

  /// MAC 全屏 Fn 弹出面板里的自定义按键（可多个，如 F4 / F5 / 自定义键）。
  /// 默认 F4（custom1，与电脑端按键映射的自定义键 1 对应）+ F5/F6/F7。
  static const List<String> defaultMacFnKeys = ['custom1', 'f5', 'f6', 'f7'];

  /// Fn 面板可选的按键目录（键 id → 默认键面名）。
  static const List<(String, String)> macFnKeyCatalog = [
    ('custom1', '自定义键 1'),
    ('custom2', '自定义键 2'),
    ('custom3', '自定义键 3'),
    ('f1', 'F1'),
    ('f2', 'F2'),
    ('f3', 'F3'),
    ('f4', 'F4'),
    ('f5', 'F5'),
    ('f6', 'F6'),
    ('f7', 'F7'),
    ('f8', 'F8'),
    ('f9', 'F9'),
    ('f10', 'F10'),
    ('f11', 'F11'),
    ('f12', 'F12'),
    ('tab', 'Tab'),
    ('del', 'Delete'),
    ('ok', '回车'),
    ('home', 'Home'),
    ('backspace', 'Backspace'),
  ];

  static bool isMacFnKey(String id) => macFnKeyCatalog.any((e) => e.$1 == id);

  /// Fn 面板按键显示名：电脑端下发的自定义键名优先，其次默认键名 / 旧侧键别名。
  static String macFnKeyLabel(String id, [Map<String, String>? labels]) {
    final custom = labels?[id];
    if (custom != null && custom.isNotEmpty) return custom;
    for (final (key, label) in macFnKeyCatalog) {
      if (key == id) {
        if (id == 'custom1') return 'F4';
        if (id == 'custom2') return 'Backspace';
        return label;
      }
    }
    return id;
  }

  List<String> _macFnKeys = List<String>.from(defaultMacFnKeys);
  List<String> get macFnKeys => List.unmodifiable(_macFnKeys);

  Future<void> setMacFnKeys(List<String> keys) async {
    final next = <String>[];
    for (final id in keys) {
      if (!isMacFnKey(id) || next.contains(id)) continue;
      if (next.length >= 8) break;
      next.add(id);
    }
    if (next.isEmpty) return;
    if (next.length == _macFnKeys.length &&
        List.generate(
          next.length,
          (i) => next[i] == _macFnKeys[i],
        ).every((e) => e)) {
      return;
    }
    _macFnKeys = next;
    notifyListeners();
    try {
      final sp = await SharedPreferences.getInstance();
      await sp.setStringList(_kMacFnKeys, next);
    } catch (_) {}
  }

  Future<void> toggleMacFnKey(String id) async {
    if (!isMacFnKey(id)) return;
    final next = List<String>.from(_macFnKeys);
    if (next.contains(id)) {
      if (next.length <= 1) return; // 至少保留一个
      next.remove(id);
    } else {
      if (next.length >= 8) return; // 最多 8 个，保证 Fn 弹出面板不溢出屏幕
      next.add(id);
    }
    await setMacFnKeys(next);
  }

  static const List<SideKeySlot> defaultLeftSideKeys = [
    SideKeySlot(enabled: true, action: 'home'),
    SideKeySlot(enabled: true, action: 'custom1'),
    SideKeySlot(enabled: true, action: 'space'),
  ];

  static const List<SideKeySlot> defaultRightSideKeys = [
    SideKeySlot(enabled: true, action: 'esc'),
    SideKeySlot(enabled: true, action: 'custom2'),
    SideKeySlot(enabled: true, action: 'tab'),
  ];

  /// MAC 全屏侧键可选动作（对应电脑端按键映射的宏 ID）
  static const List<(String, String)> sideKeyActions = [
    ('home', '主页'),
    ('esc', '退出'),
    ('tab', 'Tab'),
    ('space', '空格'),
    ('ok', '回车'),
    ('up', '上'),
    ('down', '下'),
    ('left', '左'),
    ('right', '右'),
    ('custom1', 'F4'),
    ('custom2', 'Backspace'),
    ('custom3', '自定义3'),
    ('volumeup', '音量+'),
    ('volumedown', '音量-'),
    ('mediaback', '上一首'),
    ('mediaforward', '下一首'),
  ];

  static String sideKeyLabel(String action) {
    for (final (key, label) in sideKeyActions) {
      if (key == action) return label;
    }
    return action;
  }

  /// 四指 / 五指手势可选动作：语音开关类在手机本地执行，其余为语义手势或鼠标键
  static const List<(String, String)> gestureActionOptions = [
    ('off', '关闭'),
    ('voice', '语音开关'),
    ('voice_always_on', '语音常开'),
    ('lookup', '查词'),
    ('mission_control', '调度中心 / 任务视图'),
    ('show_desktop', '显示桌面'),
    ('space_left', '上一桌面'),
    ('space_right', '下一桌面'),
    ('launchpad', '启动台 / 开始菜单'),
    ('zoom_in', '放大'),
    ('zoom_out', '缩小'),
    ('rotate_left', '左旋转'),
    ('rotate_right', '右旋转'),
    ('volumeup', '音量+'),
    ('volumedown', '音量-'),
    ('left', '鼠标左键'),
    ('right', '鼠标右键'),
    ('middle', '鼠标中键'),
  ];

  static String gestureActionLabel(String action) {
    for (final (key, label) in gestureActionOptions) {
      if (key == action) return label;
    }
    return action;
  }

  /// 单指按住不动多久触发「长按动作」（毫秒）。
  ///
  /// 行业参考：Android `ViewConfiguration.getLongPressTimeout()` 与 iOS
  /// `UILongPressGestureRecognizer` 都是 500ms，但那是「触屏点按」标准；
  /// 触控板上单指按住再拖动去选中文字/文件，100~300ms 就已起步，500ms 正好
  /// 落在拖拽选中的误判窗口里。这里按「静止按住 ≥1 秒才触发」设计，默认
  /// 1200ms，可调 800~2000ms（步进 100），并把右键主入口交给双指轻点
  /// （对齐妙控板 / Windows 精确式触控板），彻底避开与选中操作抢手势。
  static const int longPressMinMs = 800;
  static const int longPressMaxMs = 2000;
  static const int longPressStepMs = 100;
  static const int longPressDefaultMs = 1200;

  static int _normLongPressMs(num value) {
    final n = (value / longPressStepMs).round() * longPressStepMs;
    return n.clamp(longPressMinMs, longPressMaxMs);
  }

  int _longPressMs = longPressDefaultMs;
  int get longPressMs => _longPressMs;

  // ---------------------------------------- 启动默认项（每次冷启动自动应用）
  /// 启动时是否默认打开 HID 总开关；蓝牙注册仍受「蓝牙模式」闸门限制。
  bool _bootHidEnabled = true;
  bool get bootHidEnabled => _bootHidEnabled;

  /// 启动时是否默认进入触控板模式；关闭则指针输入置为 off（按键/语音照常）。
  bool _bootTouchpadEnabled = true;
  bool get bootTouchpadEnabled => _bootTouchpadEnabled;

  /// 启动时是否默认打开飞鼠；默认关闭，避免一进 App 光标就跟着手机倾斜跑。
  bool _bootAirMouseEnabled = false;
  bool get bootAirMouseEnabled => _bootAirMouseEnabled;

  // ------------------------------------------------------------ 输入法出字模式
  /// 语音输入模式（VoiceMode.id）：1 输入法手动 / 2 输入法自动 / 3 手机本地识别 /
  /// 4 音频流直传。持久化，避免重启后用户选的模式被重置回默认。
  int _voiceMode = 4;
  int get voiceMode => _voiceMode;

  /// 输入法出字：识别到文字后是否自动发送到电脑（默认开）。
  bool _imeAutoSend = true;
  bool get imeAutoSend => _imeAutoSend;

  /// 自动发送判稳延迟：文字停止变化多久后发送（毫秒）。
  static const int imeAutoSendDelayDefaultMs = 700;
  static const int imeAutoSendDelayMinMs = 300;
  static const int imeAutoSendDelayMaxMs = 2000;
  static int normImeAutoSendDelay(num value) =>
      value.round().clamp(imeAutoSendDelayMinMs, imeAutoSendDelayMaxMs);
  int _imeAutoSendDelay = imeAutoSendDelayDefaultMs;
  int get imeAutoSendDelay => _imeAutoSendDelay;

  // ------------------------------------------------------------ 触控板手势
  /// 手势 → 鼠标键的映射。'off' 表示该手势不发送任何按键。
  /// 双指轻点默认右键（对齐妙控板）；三指轻点默认中键（可选查词/关闭）。
  String _twoFingerClick = 'right';
  String get twoFingerClick => _twoFingerClick;

  String _threeFingerClick = 'middle';
  String get threeFingerClick => _threeFingerClick;

  String _longPressAction = 'lookup';
  String get longPressAction => _longPressAction;

  // ---------------------------------------------------------------- DPI
  /// DPI 档位范围：100 ~ 1000，步进 50；实际倍率 = DPI / 200（1000 DPI = 5.0x，
  /// 与旧版飞鼠灵敏度 1.0~5.0x 对应，旧配置可无损迁移）。
  static const int dpiMin = 100;
  static const int dpiMax = 1000;
  static const int dpiStep = 50;
  static const double dpiPerX = 200.0;

  static int _normDpi(num value) {
    final n = (value / dpiStep).round() * dpiStep;
    return n.clamp(dpiMin, dpiMax);
  }

  /// 触控板与飞鼠使用不同的 DPI，且 WIN / MAC 模式也各自独立保存。
  int _touchpadDpiWin = 500;
  int _touchpadDpiMac = 400;
  int _airDpiWin = 500;
  int _airDpiMac = 450;

  int get touchpadDpiWin => _touchpadDpiWin;
  int get touchpadDpiMac => _touchpadDpiMac;
  int get airDpiWin => _airDpiWin;
  int get airDpiMac => _airDpiMac;

  /// 当前平台模式下生效的触控板 / 飞鼠 DPI
  int get touchpadDpi =>
      platformMode == 'mac' ? _touchpadDpiMac : _touchpadDpiWin;
  int get airDpi => platformMode == 'mac' ? _airDpiMac : _airDpiWin;

  /// 当前平台模式下触控板的灵敏度倍率（兼容旧接口）
  double get touchpadSensitivity => touchpadDpi / dpiPerX;

  // ---------------------------------------------------------------- 飞鼠
  /// 当前平台模式下飞鼠的灵敏度倍率（兼容旧接口）
  double get airSensitivity => airDpi / dpiPerX;

  /// 平滑系数（0 = 完全跟手，0.9 = 很顺但略滞后）
  double _airSmoothing = 0.55;
  double get airSmoothing => _airSmoothing;

  /// 上下反向
  bool _airInvertY = false;
  bool get airInvertY => _airInvertY;

  /// 飞鼠箭头颜色（ARGB）
  int _airArrowColor = 0xFF26B36B;
  int get airArrowColor => _airArrowColor;

  /// 飞鼠箭头大小（逻辑像素）
  double _airArrowSize = 26;
  double get airArrowSize => _airArrowSize;

  // ---------------------------------------------------------------- 界面
  /// 触控板移动轨迹（淡蓝小点渐隐）。默认开启，由设置页开关控制。
  bool _showTrail = true;
  bool get showTrail => _showTrail;

  Future<void> setShowTrail(bool v) async {
    if (v == _showTrail) return;
    _showTrail = v;
    notifyListeners();
    await _persist(_kShowTrail, v);
  }

  /// 调试模式：界面显示调试信息与调试日志面板。
  bool _debugMode = false;
  bool get debugMode => _debugMode;

  Future<void> setDebugMode(bool v) async {
    if (v == _debugMode) return;
    _debugMode = v;
    notifyListeners();
    await _persist(_kDebugMode, v);
  }

  /// 把 App 调试日志经 CTRL 通道转发到电脑端（Debug 包 / 正式版都可用）。
  bool _debugForward = false;
  bool get debugForward => _debugForward;

  Future<void> setDebugForward(bool v) async {
    if (v == _debugForward) return;
    _debugForward = v;
    DebugLog.instance.setForward(v);
    notifyListeners();
    await _persist(_kDebugForward, v);
  }

  // ---------------------------------------------------------------- 双击
  static const _kDoubleKeys = 'keymap.doubleKeys';

  /// 电脑端配了「双击」的按键 id：只有这些键才启用 250ms 双击判定
  Set<String> _doubleKeys = <String>{};
  Set<String> get doubleKeys => _doubleKeys;

  Future<void> setDoubleKeys(List<String> keys) async {
    final next = keys.whereType<String>().toSet();
    if (next.length == _doubleKeys.length && next.containsAll(_doubleKeys)) {
      return;
    }
    _doubleKeys = next;
    notifyListeners();
    try {
      final sp = await SharedPreferences.getInstance();
      await sp.setStringList(_kDoubleKeys, next.toList());
    } catch (_) {}
  }

  // ---------------------------------------------------------------- 键面名称
  static const _kKeyLabels = 'keymap.labels';

  /// 电脑端下发的自定义键面名称（按键 id → 显示文本，如 custom1 → F4）
  Map<String, String> _keyLabels = <String, String>{};
  Map<String, String> get keyLabels => _keyLabels;
  String? keyLabel(String button) => _keyLabels[button];

  Future<void> setKeyLabels(Map<String, dynamic> labels) async {
    final next = <String, String>{};
    labels.forEach((key, value) {
      final text = value?.toString().trim() ?? '';
      if (text.isNotEmpty) next[key] = text;
    });
    if (next.length == _keyLabels.length &&
        next.entries.every((e) => _keyLabels[e.key] == e.value)) {
      return;
    }
    _keyLabels = next;
    notifyListeners();
    try {
      final sp = await SharedPreferences.getInstance();
      await sp.setString(_kKeyLabels, jsonEncode(next));
    } catch (_) {}
  }

  bool _loaded = false;
  bool get loaded => _loaded;

  /// 读取语音模式；旧版编号一次性迁移到新顺序（1 手动 / 2 自动 / 3 本地 / 4 音频流）：
  /// 旧 4（输入法自动发送）→ 2，旧 2（本地识别）→ 3，旧 3（音频流直传）→ 4。
  Future<int> _loadVoiceMode(SharedPreferences sp) async {
    const def = 4; // 音频流直传
    const valid = {1, 2, 3, 4};
    final saved = sp.getInt(_kVoiceMode);
    if (sp.getBool(_kVoiceModeOrderV2) ?? false) {
      return valid.contains(saved) ? saved! : def;
    }
    const migrate = {1: 1, 2: 3, 3: 4, 4: 2};
    final mapped = saved == null ? def : (migrate[saved] ?? def);
    try {
      if (mapped != saved) await sp.setInt(_kVoiceMode, mapped);
      await sp.setBool(_kVoiceModeOrderV2, true);
    } catch (_) {}
    return mapped;
  }

  Future<void> load() async {
    try {
      final sp = await SharedPreferences.getInstance();
      _longPressMs = sp.getInt(_kLongPressMs) ?? longPressDefaultMs;
      _bootHidEnabled = sp.getBool(_kBootHid) ?? true;
      _bootTouchpadEnabled = sp.getBool(_kBootTouchpad) ?? true;
      _bootAirMouseEnabled = sp.getBool(_kBootAirMouse) ?? false;
      _voiceMode = await _loadVoiceMode(sp);
      _imeAutoSend = sp.getBool(_kImeAutoSend) ?? true;
      _imeAutoSendDelay = normImeAutoSendDelay(
        sp.getInt(_kImeAutoSendDelay) ?? imeAutoSendDelayDefaultMs,
      );
      _twoFingerClick = sp.getString(_kTwoFinger) ?? 'right';
      _threeFingerClick = sp.getString(_kThreeFinger) ?? 'middle';
      _longPressAction = sp.getString(_kLongPressAction) ?? 'lookup';
      _platformMode = sp.getString(_kPlatformMode) == 'mac' ? 'mac' : 'win';
      _scrollSpeed = (sp.getDouble(_kScrollSpeed) ?? 1.0).clamp(0.4, 2.5);
      _multiFingerGestures = sp.getBool(_kMultiFinger) ?? true;
      _threeFingerDrag = sp.getBool(_kThreeFingerDrag) ?? false;
      _pinchZoom = sp.getBool(_kPinchZoom) ?? true;
      _rotateEnabled = sp.getBool(_kRotate) ?? true;
      _hapticEnabled = sp.getBool(_kHaptic) ?? true;
      final hl = sp.getString(_kHapticLevel) ?? 'system';
      _hapticLevel = hapticLevels.contains(hl) ? hl : 'system';
      final hr = sp.getString(_kHapticRhythm) ?? 'system';
      _hapticRhythm = hapticRhythms.contains(hr) ? hr : 'system';
      _edgeFilter = sp.getBool(_kEdgeFilter) ?? true;
      _palmRejection = sp.getBool(_kPalmRejection) ?? true;
      _pressureClick = sp.getBool(_kPressureClick) ?? false;
      _fourLeftAction = sp.getString(_kFourLeft) ?? 'space_left';
      _fourRightAction = sp.getString(_kFourRight) ?? 'space_right';
      _fourUpAction = sp.getString(_kFourUp) ?? 'off';
      _fourDownAction = sp.getString(_kFourDown) ?? 'show_desktop';
      _fiveTapAction = sp.getString(_kFiveTap) ?? 'voice';
      _fiveDoubleTapAction = sp.getString(_kFiveDoubleTap) ?? 'voice_always_on';
      _fivePinchAction = sp.getString(_kFivePinch) ?? 'launchpad';
      _fiveSpreadAction = sp.getString(_kFiveSpread) ?? 'show_desktop';
      _padTouchpadRatio = (sp.getDouble(_kPadTouchpadRatio) ?? 0.38).clamp(
        0.18,
        0.72,
      );
      _macCapsuleVisible = sp.getBool(_kMacCapsuleVisible) ?? true;
      _macCapsuleOpacity = (sp.getDouble(_kMacCapsuleOpacity) ?? 0.85).clamp(
        0.15,
        1.0,
      );
      _leftSideKeys = _decodeSideKeys(sp.getString(_kSideKeys), 'left');
      _rightSideKeys = _decodeSideKeys(sp.getString(_kSideKeys), 'right');
      final fnKeys = sp.getStringList(_kMacFnKeys);
      if (fnKeys != null) {
        final kept = fnKeys.where(isMacFnKey).toSet().toList();
        _macFnKeys = kept.isEmpty ? List<String>.from(defaultMacFnKeys) : kept;
      }
      _touchpadDpiWin = _normDpi(sp.getInt(_kTouchpadDpiWin) ?? 500);
      _touchpadDpiMac = _normDpi(sp.getInt(_kTouchpadDpiMac) ?? 400);
      final hasAirWin = sp.containsKey(_kAirDpiWin);
      final hasAirMac = sp.containsKey(_kAirDpiMac);
      _airDpiWin = _normDpi(sp.getInt(_kAirDpiWin) ?? 500);
      _airDpiMac = _normDpi(sp.getInt(_kAirDpiMac) ?? 450);
      if (!hasAirWin && !hasAirMac) {
        // 旧版本只有单一 air.sensitivity：迁移到当前两个模式，避免老用户手感丢失
        final legacyAir = sp.getDouble(_kAirSensitivity);
        if (legacyAir != null) {
          final dpi = _normDpi(legacyAir * dpiPerX);
          _airDpiWin = dpi;
          _airDpiMac = dpi;
        }
      }
      _airSmoothing = (sp.getDouble(_kAirSmoothing) ?? 0.55).clamp(0.0, 0.8);
      _airInvertY = sp.getBool(_kAirInvertY) ?? false;
      _airArrowColor = sp.getInt(_kAirArrowColor) ?? 0xFF26B36B;
      _airArrowSize = sp.getDouble(_kAirArrowSize) ?? 26;
      _showTrail = sp.getBool(_kShowTrail) ?? true;
      _debugMode = sp.getBool(_kDebugMode) ?? false;
      _debugForward = sp.getBool(_kDebugForward) ?? false;
      _doubleKeys = (sp.getStringList(_kDoubleKeys) ?? const []).toSet();
      final rawLabels = sp.getString(_kKeyLabels);
      if (rawLabels != null && rawLabels.isNotEmpty) {
        final decoded = jsonDecode(rawLabels);
        if (decoded is Map) {
          _keyLabels = decoded.map(
            (key, value) => MapEntry(key.toString(), value.toString()),
          );
        }
      }
    } catch (_) {
      // 读取失败就用默认值，不影响功能
    }
    _longPressMs = _normLongPressMs(_longPressMs);
    // 恢复上次的日志转发开关（DebugLog 在 main 里已 install）
    DebugLog.instance.setForward(_debugForward);
    _loaded = true;
    notifyListeners();
  }

  Future<void> setTwoFingerClick(String action) async {
    if (action == _twoFingerClick) return;
    _twoFingerClick = action;
    notifyListeners();
    try {
      final sp = await SharedPreferences.getInstance();
      await sp.setString(_kTwoFinger, action);
    } catch (_) {}
  }

  Future<void> setThreeFingerClick(String action) async {
    if (action == _threeFingerClick) return;
    _threeFingerClick = action;
    notifyListeners();
    try {
      final sp = await SharedPreferences.getInstance();
      await sp.setString(_kThreeFinger, action);
    } catch (_) {}
  }

  Future<void> setBootHidEnabled(bool v) async {
    if (v == _bootHidEnabled) return;
    _bootHidEnabled = v;
    notifyListeners();
    await _persist(_kBootHid, v);
  }

  Future<void> setBootTouchpadEnabled(bool v) async {
    if (v == _bootTouchpadEnabled) return;
    _bootTouchpadEnabled = v;
    notifyListeners();
    await _persist(_kBootTouchpad, v);
  }

  Future<void> setBootAirMouseEnabled(bool v) async {
    if (v == _bootAirMouseEnabled) return;
    _bootAirMouseEnabled = v;
    notifyListeners();
    await _persist(_kBootAirMouse, v);
  }

  Future<void> setVoiceMode(int id) async {
    if (id == _voiceMode) return;
    _voiceMode = id;
    notifyListeners();
    await _persist(_kVoiceMode, id);
  }

  Future<void> setImeAutoSend(bool v) async {
    if (v == _imeAutoSend) return;
    _imeAutoSend = v;
    notifyListeners();
    await _persist(_kImeAutoSend, v);
  }

  Future<void> setImeAutoSendDelay(int ms) async {
    final v = normImeAutoSendDelay(ms);
    if (v == _imeAutoSendDelay) return;
    _imeAutoSendDelay = v;
    notifyListeners();
    await _persist(_kImeAutoSendDelay, v);
  }

  Future<void> setLongPressAction(String action) async {
    if (action == _longPressAction) return;
    _longPressAction = action;
    notifyListeners();
    try {
      final sp = await SharedPreferences.getInstance();
      await sp.setString(_kLongPressAction, action);
    } catch (_) {}
  }

  Future<void> setLongPressMs(int ms) async {
    final v = _normLongPressMs(ms);
    if (v == _longPressMs) return;
    _longPressMs = v;
    notifyListeners();
    try {
      final sp = await SharedPreferences.getInstance();
      await sp.setInt(_kLongPressMs, v);
    } catch (_) {}
  }

  Future<void> setTouchpadDpiWin(int v) async {
    final next = _normDpi(v);
    if (next == _touchpadDpiWin) return;
    _touchpadDpiWin = next;
    notifyListeners();
    await _persist(_kTouchpadDpiWin, next);
  }

  Future<void> setTouchpadDpiMac(int v) async {
    final next = _normDpi(v);
    if (next == _touchpadDpiMac) return;
    _touchpadDpiMac = next;
    notifyListeners();
    await _persist(_kTouchpadDpiMac, next);
  }

  Future<void> setAirDpiWin(int v) async {
    final next = _normDpi(v);
    if (next == _airDpiWin) return;
    _airDpiWin = next;
    notifyListeners();
    await _persist(_kAirDpiWin, next);
  }

  Future<void> setAirDpiMac(int v) async {
    final next = _normDpi(v);
    if (next == _airDpiMac) return;
    _airDpiMac = next;
    notifyListeners();
    await _persist(_kAirDpiMac, next);
  }

  /// 只修改当前平台模式对应的触控板 DPI
  Future<void> setTouchpadDpi(int v) =>
      platformMode == 'mac' ? setTouchpadDpiMac(v) : setTouchpadDpiWin(v);

  /// 只修改当前平台模式对应的飞鼠 DPI
  Future<void> setAirDpi(int v) =>
      platformMode == 'mac' ? setAirDpiMac(v) : setAirDpiWin(v);

  /// 旧接口：按倍率设置当前平台模式的触控板灵敏度
  Future<void> setTouchpadSensitivity(double v) =>
      setTouchpadDpi((v * dpiPerX).round());

  Future<void> setAirSensitivity(double v) async {
    // 旧接口/电脑端单值下发：只作用于当前平台模式，另一模式保持自己的 DPI
    await setAirDpi((v * dpiPerX).round());
  }

  Future<void> setAirSmoothing(double v) async {
    _airSmoothing = v.clamp(0.0, 0.8);
    notifyListeners();
    try {
      final sp = await SharedPreferences.getInstance();
      await sp.setDouble(_kAirSmoothing, _airSmoothing);
    } catch (_) {}
  }

  Future<void> setAirInvertY(bool v) async {
    _airInvertY = v;
    notifyListeners();
    try {
      final sp = await SharedPreferences.getInstance();
      await sp.setBool(_kAirInvertY, v);
    } catch (_) {}
  }

  Future<void> setAirArrow(int color, double size) async {
    _airArrowColor = color;
    _airArrowSize = size.clamp(12.0, 56.0);
    notifyListeners();
    try {
      final sp = await SharedPreferences.getInstance();
      await sp.setInt(_kAirArrowColor, _airArrowColor);
      await sp.setDouble(_kAirArrowSize, _airArrowSize);
    } catch (_) {}
  }

  // ------------------------------------------------------------ 触控板扩展
  Future<void> _persist(String key, Object value) async {
    try {
      final sp = await SharedPreferences.getInstance();
      if (value is bool) {
        await sp.setBool(key, value);
      } else if (value is double) {
        await sp.setDouble(key, value);
      } else if (value is int) {
        await sp.setInt(key, value);
      } else if (value is String) {
        await sp.setString(key, value);
      }
    } catch (_) {}
  }

  Future<void> setPlatformMode(String value) async {
    final v = value == 'mac' ? 'mac' : 'win';
    if (v == _platformMode) return;
    _platformMode = v;
    notifyListeners();
    await _persist(_kPlatformMode, v);
  }

  Future<void> setScrollSpeed(double v) async {
    final next = v.clamp(0.4, 2.5).toDouble();
    if ((next - _scrollSpeed).abs() < 0.001) return;
    _scrollSpeed = next;
    notifyListeners();
    await _persist(_kScrollSpeed, next);
  }

  Future<void> setMultiFingerGestures(bool v) async {
    if (v == _multiFingerGestures) return;
    _multiFingerGestures = v;
    notifyListeners();
    await _persist(_kMultiFinger, v);
  }

  Future<void> setThreeFingerDrag(bool v) async {
    if (v == _threeFingerDrag) return;
    _threeFingerDrag = v;
    notifyListeners();
    await _persist(_kThreeFingerDrag, v);
  }

  Future<void> setPinchZoom(bool v) async {
    if (v == _pinchZoom) return;
    _pinchZoom = v;
    notifyListeners();
    await _persist(_kPinchZoom, v);
  }

  Future<void> setRotateEnabled(bool v) async {
    if (v == _rotateEnabled) return;
    _rotateEnabled = v;
    notifyListeners();
    await _persist(_kRotate, v);
  }

  Future<void> setHapticEnabled(bool v) async {
    if (v == _hapticEnabled) return;
    _hapticEnabled = v;
    notifyListeners();
    await _persist(_kHaptic, v);
  }

  Future<void> setHapticLevel(String v) async {
    if (!hapticLevels.contains(v)) return;
    if (v == _hapticLevel) return;
    _hapticLevel = v;
    notifyListeners();
    await _persist(_kHapticLevel, v);
  }

  Future<void> setHapticRhythm(String v) async {
    if (!hapticRhythms.contains(v)) return;
    if (v == _hapticRhythm) return;
    _hapticRhythm = v;
    notifyListeners();
    await _persist(_kHapticRhythm, v);
  }

  Future<void> setEdgeFilter(bool v) async {
    if (v == _edgeFilter) return;
    _edgeFilter = v;
    notifyListeners();
    await _persist(_kEdgeFilter, v);
  }

  Future<void> setPalmRejection(bool v) async {
    if (v == _palmRejection) return;
    _palmRejection = v;
    notifyListeners();
    await _persist(_kPalmRejection, v);
  }

  Future<void> setPressureClick(bool v) async {
    if (v == _pressureClick) return;
    _pressureClick = v;
    notifyListeners();
    await _persist(_kPressureClick, v);
  }

  Future<void> setFourAction(String dir, String value) async {
    final v = value.trim().toLowerCase();
    switch (dir) {
      case 'left':
        if (_fourLeftAction == v) return;
        _fourLeftAction = v;
      case 'right':
        if (_fourRightAction == v) return;
        _fourRightAction = v;
      case 'up':
        if (_fourUpAction == v) return;
        _fourUpAction = v;
      case 'down':
        if (_fourDownAction == v) return;
        _fourDownAction = v;
      default:
        return;
    }
    notifyListeners();
    final key = switch (dir) {
      'left' => _kFourLeft,
      'right' => _kFourRight,
      'up' => _kFourUp,
      _ => _kFourDown,
    };
    await _persist(key, v);
  }

  Future<void> setFiveAction(String gesture, String value) async {
    final v = value.trim().toLowerCase();
    switch (gesture) {
      case 'tap':
        if (_fiveTapAction == v) return;
        _fiveTapAction = v;
      case 'double':
        if (_fiveDoubleTapAction == v) return;
        _fiveDoubleTapAction = v;
      case 'pinch':
        if (_fivePinchAction == v) return;
        _fivePinchAction = v;
      case 'spread':
        if (_fiveSpreadAction == v) return;
        _fiveSpreadAction = v;
      default:
        return;
    }
    notifyListeners();
    final key = switch (gesture) {
      'tap' => _kFiveTap,
      'double' => _kFiveDoubleTap,
      'pinch' => _kFivePinch,
      _ => _kFiveSpread,
    };
    await _persist(key, v);
  }

  Future<void> setPadTouchpadRatio(double v) async {
    final next = v.clamp(0.18, 0.72).toDouble();
    if ((next - _padTouchpadRatio).abs() < 0.001) return;
    _padTouchpadRatio = next;
    notifyListeners();
    await _persist(_kPadTouchpadRatio, next);
  }

  Future<void> setMacCapsuleVisible(bool v) async {
    if (v == _macCapsuleVisible) return;
    _macCapsuleVisible = v;
    notifyListeners();
    await _persist(_kMacCapsuleVisible, v);
  }

  Future<void> setMacCapsuleOpacity(double v) async {
    final next = v.clamp(0.15, 1.0).toDouble();
    if ((next - _macCapsuleOpacity).abs() < 0.001) return;
    _macCapsuleOpacity = next;
    notifyListeners();
    await _persist(_kMacCapsuleOpacity, next);
  }

  List<SideKeySlot>? _parseSideKeySlots(dynamic arr, String side) {
    if (arr is! List || arr.length != 3) return null;
    final out = <SideKeySlot>[];
    for (final item in arr) {
      if (item is! Map) return null;
      final action = item['action']?.toString() ?? '';
      if (!sideKeyActions.any((e) => e.$1 == action)) return null;
      final rawLabel = (item['label'] ?? item['name'] ?? '').toString().trim();
      out.add(
        SideKeySlot(
          enabled: item['enabled'] != false,
          action: action,
          label: rawLabel.length > 12 ? rawLabel.substring(0, 12) : rawLabel,
        ),
      );
    }
    return out;
  }

  List<SideKeySlot> _decodeSideKeys(String? raw, String side) {
    final fallback = List<SideKeySlot>.from(
      side == 'left' ? defaultLeftSideKeys : defaultRightSideKeys,
    );
    if (raw == null || raw.isEmpty) return fallback;
    try {
      final obj = jsonDecode(raw);
      if (obj is! Map) return fallback;
      return _parseSideKeySlots(obj[side], side) ?? fallback;
    } catch (_) {
      return fallback;
    }
  }

  /// 接收电脑端下发的 MAC 全屏侧键配置（与按键映射一同推送）。
  Future<void> setSideKeys(Map<String, dynamic> payload) async {
    final left = _parseSideKeySlots(payload['left'], 'left');
    final right = _parseSideKeySlots(payload['right'], 'right');
    if (left == null && right == null) return;
    var changed = false;
    if (left != null && !_sameSideKeys(left, _leftSideKeys)) {
      _leftSideKeys = left;
      changed = true;
    }
    if (right != null && !_sameSideKeys(right, _rightSideKeys)) {
      _rightSideKeys = right;
      changed = true;
    }
    if (!changed) return;
    notifyListeners();
    await _persistSideKeys();
  }

  bool _sameSideKeys(List<SideKeySlot> a, List<SideKeySlot> b) {
    if (a.length != b.length) return false;
    for (var i = 0; i < a.length; i++) {
      if (a[i].enabled != b[i].enabled ||
          a[i].action != b[i].action ||
          a[i].label != b[i].label) {
        return false;
      }
    }
    return true;
  }

  Future<void> _persistSideKeys() async {
    final encoded = jsonEncode({
      'left': _leftSideKeys.map((e) => e.toJson()).toList(),
      'right': _rightSideKeys.map((e) => e.toJson()).toList(),
    });
    await _persist(_kSideKeys, encoded);
  }

  Future<void> setSideKey(
    String side,
    int index, {
    bool? enabled,
    String? action,
    String? label,
  }) async {
    if (index < 0 || index >= 3) return;
    if (side != 'left' && side != 'right') return;
    final list = List<SideKeySlot>.from(
      side == 'left' ? _leftSideKeys : _rightSideKeys,
    );
    final cur = list[index];
    var next = cur;
    if (enabled != null) next = next.copyWith(enabled: enabled);
    if (action != null) {
      if (!sideKeyActions.any((e) => e.$1 == action)) return;
      next = next.copyWith(action: action);
    }
    if (label != null) next = next.copyWith(label: label.trim());
    if (next.enabled == cur.enabled &&
        next.action == cur.action &&
        next.label == cur.label) {
      return;
    }
    list[index] = next;
    if (side == 'left') {
      _leftSideKeys = list;
    } else {
      _rightSideKeys = list;
    }
    notifyListeners();
    await _persistSideKeys();
  }

  /// 接收电脑端下发的全字段 profile。
  ///
  /// 兼容扁平键与 `touchpad` / `gesture` / `airmouse` / `ui` / `keymap`
  /// 等嵌套结构（扁平值优先）。只覆盖已存在的设置项，全部走现有 setter
  /// 完成校验与持久化；未知字段忽略。
  Future<void> applyRemoteProfile(Map<String, dynamic> cfg) async {
    final merged = <String, dynamic>{};
    cfg.forEach((key, value) => merged[key.toString()] = value);
    const groupKeys = [
      'touchpad',
      'gesture',
      'gestures',
      'haptic',
      'haptics',
      'ui',
      'airmouse',
      'airMouse',
      'air',
      'keymap',
    ];
    for (final key in groupKeys) {
      final group = cfg[key];
      if (group is Map) {
        group.forEach((k, v) => merged.putIfAbsent(k.toString(), () => v));
      }
    }

    dynamic pick(List<String> names) {
      for (final name in names) {
        if (merged.containsKey(name)) return merged[name];
      }
      return null;
    }

    dynamic pickIn(Map? source, List<String> names) {
      if (source == null) return null;
      for (final name in names) {
        if (source.containsKey(name)) return source[name];
      }
      return null;
    }

    bool? asBool(dynamic v) {
      if (v is bool) return v;
      if (v is num) return v != 0;
      if (v is String) {
        final s = v.toLowerCase().trim();
        if (s == 'true' || s == '1' || s == 'on') return true;
        if (s == 'false' || s == '0' || s == 'off') return false;
      }
      return null;
    }

    num? asNum(dynamic v) {
      if (v is num) return v;
      if (v is String) return num.tryParse(v.trim());
      return null;
    }

    Future<void> boolField(
      List<String> names,
      Future<void> Function(bool) setter,
    ) async {
      final v = asBool(pick(names));
      if (v != null) await setter(v);
    }

    Future<void> numField(
      List<String> names,
      Future<void> Function(double) setter,
    ) async {
      final v = asNum(pick(names));
      if (v != null) await setter(v.toDouble());
    }

    Future<void> textField(
      List<String> names,
      Future<void> Function(String) setter,
    ) async {
      final v = pick(names);
      if (v is String) await setter(v);
    }

    // ---- 平台 / 触控板 ----
    final platform = pick(['platformMode', 'platform_mode', 'systemMode']);
    if (platform != null) {
      await setPlatformMode(
        platform.toString().toLowerCase() == 'mac' ? 'mac' : 'win',
      );
    }
    final touchGroup = cfg['touchpad'];
    final touchMap = touchGroup is Map ? touchGroup : null;
    final tpWin = asNum(
      pickIn(touchMap, ['dpiWin', 'touchpadDpiWin']) ??
          pick(['touchpadDpiWin', 'touchpad_dpi_win', 'dpiWin']),
    );
    final tpMac = asNum(
      pickIn(touchMap, ['dpiMac', 'touchpadDpiMac']) ??
          pick(['touchpadDpiMac', 'touchpad_dpi_mac', 'dpiMac']),
    );
    if (tpWin != null) await setTouchpadDpiWin(tpWin.round());
    if (tpMac != null) await setTouchpadDpiMac(tpMac.round());
    if (tpWin == null && tpMac == null) {
      final tpSens =
          asNum(pickIn(touchMap, ['sensitivity'])) ??
          asNum(
            pickIn(cfg, [
              'touchpadSensitivity',
              'touchpad_sensitivity',
              'sensitivity',
            ]),
          );
      if (tpSens != null) await setTouchpadSensitivity(tpSens.toDouble());
    }
    await numField(['scrollSpeed', 'scroll_speed'], setScrollSpeed);
    await boolField([
      'multiFingerGestures',
      'multiFinger',
      'multi_finger',
    ], setMultiFingerGestures);
    await boolField([
      'threeFingerDrag',
      'three_finger_drag',
    ], setThreeFingerDrag);
    await boolField(['pinchZoom', 'pinch_zoom'], setPinchZoom);
    await boolField(['rotateEnabled', 'rotate', 'rotation'], setRotateEnabled);
    await boolField(['pressureClick', 'pressure_click'], setPressureClick);
    await boolField(['edgeFilter', 'edge_filter'], setEdgeFilter);
    await boolField(['palmRejection', 'palm_rejection'], setPalmRejection);
    await numField([
      'longPressMs',
      'long_press_ms',
    ], (v) => setLongPressMs(v.round()));
    // 启动默认项也可由电脑端下发的 profile 覆盖
    await boolField(['bootHidEnabled', 'boot_hid_enabled'], setBootHidEnabled);
    await boolField([
      'bootTouchpadEnabled',
      'boot_touchpad_enabled',
    ], setBootTouchpadEnabled);
    await boolField([
      'bootAirMouseEnabled',
      'boot_air_mouse_enabled',
    ], setBootAirMouseEnabled);
    await textField([
      'longPressAction',
      'long_press_action',
    ], setLongPressAction);
    await textField(['twoFingerClick', 'two_finger_click'], setTwoFingerClick);
    await textField([
      'threeFingerClick',
      'three_finger_click',
    ], setThreeFingerClick);

    // ---- 触感反馈 / 界面 ----
    await boolField(['hapticEnabled', 'haptic', 'vibration'], setHapticEnabled);
    await textField(['hapticLevel', 'haptic_level'], setHapticLevel);
    await textField(['hapticRhythm', 'haptic_rhythm'], setHapticRhythm);
    await boolField(['showTrail', 'show_trail'], setShowTrail);
    await boolField(['debugMode', 'debug_mode'], setDebugMode);
    await boolField(['debugForward', 'debug_forward'], setDebugForward);
    await boolField([
      'macCapsuleVisible',
      'macCapsule',
      'capsuleVisible',
    ], setMacCapsuleVisible);
    await numField([
      'macCapsuleOpacity',
      'capsuleOpacity',
    ], setMacCapsuleOpacity);

    // ---- 四指 / 五指动作 ----
    final four = pick(['fourFinger', 'fourFingerActions', 'four']);
    for (final dir in ['left', 'right', 'up', 'down']) {
      final v =
          pickIn(four is Map ? four : null, [dir]) ??
          pick([
            'four${dir[0].toUpperCase()}${dir.substring(1)}Action',
            'four_$dir',
            'four${dir[0].toUpperCase()}${dir.substring(1)}',
          ]);
      if (v is String) await setFourAction(dir, v);
    }
    final five = pick(['fiveFinger', 'fiveFingerActions', 'five']);
    for (final gesture in ['tap', 'double', 'pinch', 'spread']) {
      final v =
          pickIn(five is Map ? five : null, [gesture]) ??
          pick([
            if (gesture == 'double') 'fiveDoubleTapAction',
            'five${gesture[0].toUpperCase()}${gesture.substring(1)}Action',
            'five_$gesture',
            'five${gesture[0].toUpperCase()}${gesture.substring(1)}',
          ]);
      if (v is String) await setFiveAction(gesture, v);
    }

    // ---- 侧键 / 键位映射（电脑端按键映射也随 profile 下发）----
    final side = pick(['sideKeys', 'sidekeys']);
    if (side is Map) {
      await setSideKeys(Map<String, dynamic>.from(side));
    } else {
      final left = pick(['leftSideKeys', 'left_side_keys']);
      final right = pick(['rightSideKeys', 'right_side_keys']);
      if (left is List || right is List) {
        await setSideKeys(<String, dynamic>{
          if (left is List) 'left': left,
          if (right is List) 'right': right,
        });
      }
    }
    final doubles = pick(['doubleKeys', 'double_keys', 'double']);
    if (doubles is List) {
      await setDoubleKeys(doubles.whereType<String>().toList());
    }
    final labels = pick(['labels', 'keyLabels', 'keymap.labels']);
    if (labels is Map) {
      await setKeyLabels(Map<String, dynamic>.from(labels));
    }

    // ---- 飞鼠参数 ----
    final airGroup = pick(['airmouse', 'airMouse', 'air']);
    final air = airGroup is Map ? airGroup : null;
    dynamic airPick(List<String> names) => pickIn(air, names) ?? pick(names);
    final airWin = asNum(airPick(['airDpiWin', 'air_dpi_win', 'dpiWin']));
    final airMac = asNum(airPick(['airDpiMac', 'air_dpi_mac', 'dpiMac']));
    if (airWin != null) await setAirDpiWin(airWin.round());
    if (airMac != null) await setAirDpiMac(airMac.round());
    if (airWin == null && airMac == null) {
      final airSens = asNum(
        airPick(['airSensitivity', 'air_sensitivity', 'sensitivity']),
      );
      if (airSens != null) await setAirSensitivity(airSens.toDouble());
    }
    final airSmooth = asNum(
      airPick(['airSmoothing', 'air_smoothing', 'smoothing']),
    );
    if (airSmooth != null) await setAirSmoothing(airSmooth.toDouble());
    final invert = asBool(airPick(['airInvertY', 'air_invert_y', 'invertY']));
    if (invert != null) await setAirInvertY(invert);
    final arrow = asNum(airPick(['arrowColor', 'arrow_color']));
    final arrowSize = asNum(airPick(['arrowSize', 'arrow_size']));
    if (arrow != null || arrowSize != null) {
      await setAirArrow(
        arrow?.toInt() ?? airArrowColor,
        arrowSize?.toDouble() ?? airArrowSize,
      );
    }
  }
}

class SideKeySlot {
  const SideKeySlot({
    required this.enabled,
    required this.action,
    this.label = '',
  });

  final bool enabled;
  final String action;

  /// 侧键自定义名称（空字符串表示沿用动作默认名 / 按键自定义名）。
  final String label;

  SideKeySlot copyWith({bool? enabled, String? action, String? label}) =>
      SideKeySlot(
        enabled: enabled ?? this.enabled,
        action: action ?? this.action,
        label: label ?? this.label,
      );

  Map<String, Object> toJson() => {
    'enabled': enabled,
    'action': action,
    'label': label,
  };
}

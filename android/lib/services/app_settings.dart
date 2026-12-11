import 'package:flutter/foundation.dart';
import 'package:shared_preferences/shared_preferences.dart';

/// 本地偏好设置（落盘到 SharedPreferences）。
class AppSettings extends ChangeNotifier {
  AppSettings._();
  static final AppSettings instance = AppSettings._();

  static const _kLongPressMs = 'gesture.longPressMs';
  static const _kTwoFinger = 'gesture.twoFingerClick';
  static const _kThreeFinger = 'gesture.threeFingerClick';
  static const _kLongPressAction = 'gesture.longPressAction';
  static const _kAirSensitivity = 'air.sensitivity';
  static const _kAirSmoothing = 'air.smoothing';
  static const _kAirInvertY = 'air.invertY';
  static const _kAirArrowColor = 'air.arrowColor';
  static const _kAirArrowSize = 'air.arrowSize';
  static const _kPanelFeedback = 'ui.panelFeedback';

  /// 单指按住不动多久触发「长按动作」（毫秒）。默认 500ms，范围 100~2000，步进 100。
  int _longPressMs = 500;
  int get longPressMs => _longPressMs;

  // ------------------------------------------------------------ 触控板手势
  /// 手势 → 鼠标键的映射。'off' 表示该手势不发送任何按键。
  /// 双指/三指轻点在 MIUI、ColorOS 等系统上会和「双指识屏」「三指截屏」
  /// 抢触摸事件，所以默认关闭，只保留单指轻点（左键）与长按（右键）。
  String _twoFingerClick = 'off';
  String get twoFingerClick => _twoFingerClick;

  String _threeFingerClick = 'off';
  String get threeFingerClick => _threeFingerClick;

  String _longPressAction = 'right';
  String get longPressAction => _longPressAction;

  // ---------------------------------------------------------------- 飞鼠
  /// 陀螺仪灵敏度（1.0 ~ 6.0，越大光标跑得越快）
  double _airSensitivity = 2.6;
  double get airSensitivity => _airSensitivity;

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
  /// 触控 / 飞鼠面板按下时的蓝色反馈样式：
  /// - `inset`：内缩圆角块 + 淡蓝描边（默认，留白更像一张卡片）
  /// - `full` ：无边框、无留白，铺满整个操控区
  String _panelFeedback = 'inset';
  String get panelFeedback => _panelFeedback;

  Future<void> setPanelFeedback(String v) async {
    if (v != 'inset' && v != 'full') return;
    if (v == _panelFeedback) return;
    _panelFeedback = v;
    notifyListeners();
    try {
      final sp = await SharedPreferences.getInstance();
      await sp.setString(_kPanelFeedback, v);
    } catch (_) {}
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

  bool _loaded = false;
  bool get loaded => _loaded;

  Future<void> load() async {
    try {
      final sp = await SharedPreferences.getInstance();
      _longPressMs = sp.getInt(_kLongPressMs) ?? 500;
      _twoFingerClick = sp.getString(_kTwoFinger) ?? 'off';
      _threeFingerClick = sp.getString(_kThreeFinger) ?? 'off';
      _longPressAction = sp.getString(_kLongPressAction) ?? 'right';
      _airSensitivity = (sp.getDouble(_kAirSensitivity) ?? 2.6).clamp(1.0, 5.0);
      _airSmoothing = (sp.getDouble(_kAirSmoothing) ?? 0.55).clamp(0.0, 0.8);
      _airInvertY = sp.getBool(_kAirInvertY) ?? false;
      _airArrowColor = sp.getInt(_kAirArrowColor) ?? 0xFF26B36B;
      _airArrowSize = sp.getDouble(_kAirArrowSize) ?? 26;
      final fb = sp.getString(_kPanelFeedback) ?? 'inset';
      _panelFeedback = (fb == 'full') ? 'full' : 'inset';
      _doubleKeys = (sp.getStringList(_kDoubleKeys) ?? const []).toSet();
    } catch (_) {
      // 读取失败就用默认值，不影响功能
    }
    _longPressMs = _longPressMs.clamp(100, 2000);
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
    final v = ms.clamp(100, 2000);
    if (v == _longPressMs) return;
    _longPressMs = v;
    notifyListeners();
    try {
      final sp = await SharedPreferences.getInstance();
      await sp.setInt(_kLongPressMs, v);
    } catch (_) {}
  }

  Future<void> setAirSensitivity(double v) async {
    // 1~5x：6x 时手腕 1° 就甩半个屏幕，微操不可控，上限压到 5
    _airSensitivity = v.clamp(1.0, 5.0);
    notifyListeners();
    try {
      final sp = await SharedPreferences.getInstance();
      await sp.setDouble(_kAirSensitivity, _airSensitivity);
    } catch (_) {}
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
}

import 'package:flutter/foundation.dart';
import 'package:shared_preferences/shared_preferences.dart';

/// 本地偏好设置（落盘到 SharedPreferences）。
class AppSettings extends ChangeNotifier {
  AppSettings._();
  static final AppSettings instance = AppSettings._();

  static const _kLongPressMs = 'gesture.longPressMs';
  static const _kAirSensitivity = 'air.sensitivity';
  static const _kAirSmoothing = 'air.smoothing';
  static const _kAirInvertY = 'air.invertY';
  static const _kAirArrowColor = 'air.arrowColor';
  static const _kAirArrowSize = 'air.arrowSize';

  /// 长按判定为右键的时长（毫秒）
  int _longPressMs = 2000;
  int get longPressMs => _longPressMs;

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
      _longPressMs = sp.getInt(_kLongPressMs) ?? 2000;
      _airSensitivity = sp.getDouble(_kAirSensitivity) ?? 2.6;
      _airSmoothing = sp.getDouble(_kAirSmoothing) ?? 0.55;
      _airInvertY = sp.getBool(_kAirInvertY) ?? false;
      _airArrowColor = sp.getInt(_kAirArrowColor) ?? 0xFF26B36B;
      _airArrowSize = sp.getDouble(_kAirArrowSize) ?? 26;
      _doubleKeys = (sp.getStringList(_kDoubleKeys) ?? const []).toSet();
    } catch (_) {
      // 读取失败就用默认值，不影响功能
    }
    _longPressMs = _longPressMs.clamp(500, 5000);
    _loaded = true;
    notifyListeners();
  }

  Future<void> setLongPressMs(int ms) async {
    final v = ms.clamp(500, 5000);
    if (v == _longPressMs) return;
    _longPressMs = v;
    notifyListeners();
    try {
      final sp = await SharedPreferences.getInstance();
      await sp.setInt(_kLongPressMs, v);
    } catch (_) {}
  }

  Future<void> setAirSensitivity(double v) async {
    _airSensitivity = v.clamp(1.0, 6.0);
    notifyListeners();
    try {
      final sp = await SharedPreferences.getInstance();
      await sp.setDouble(_kAirSensitivity, _airSensitivity);
    } catch (_) {}
  }

  Future<void> setAirSmoothing(double v) async {
    _airSmoothing = v.clamp(0.0, 0.9);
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

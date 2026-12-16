import 'dart:convert';

import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';

/// 应用级配置：决定正式版是否显示 Debug 功能。
///
/// 打开方式（任一满足即可）：
/// 1. 编译参数 `--dart-define=VOX_DEBUG_VISIBLE=true`；
/// 2. 随包资源 `assets/app_config.json` 中 `"show_debug": true`；
/// 3. 设备上的外部配置文件 `config.json`（位于应用外部私有目录，
///    可用 `adb push` 修改，无需重新打包）。
///
/// Debug 包（[kDebugMode]）始终显示调试功能。
class AppConfig {
  AppConfig._();

  static const bool _compileShowDebug =
      bool.fromEnvironment('VOX_DEBUG_VISIBLE', defaultValue: false);

  static bool _configShowDebug = false;
  static Map<String, dynamic> _values = const <String, dynamic>{};

  static Map<String, dynamic> get values => _values;

  /// 当前是否显示调试入口与调试浮层。
  static bool get showDebug =>
      kDebugMode || _compileShowDebug || _configShowDebug;

  /// 仅测试用：模拟配置文件开关。
  @visibleForTesting
  static void debugSetConfigFlag(bool value) {
    _configShowDebug = value;
  }

  static Future<void> load() async {
    _values = const <String, dynamic>{};
    _configShowDebug = false;
    try {
      final raw = await rootBundle.loadString('assets/app_config.json');
      _merge(_decode(raw));
    } catch (_) {
      // 资源缺失时忽略，使用默认值（隐藏）
    }
    try {
      const channel = MethodChannel('szvoxtap/native');
      final raw = await channel.invokeMethod<String>('config.read');
      if (raw != null && raw.isNotEmpty) {
        _merge(_decode(raw));
      }
    } catch (_) {
      // 非 Android 环境 / 原生未注册时忽略
    }
  }

  static Map<String, dynamic> _decode(String raw) {
    try {
      final data = jsonDecode(raw);
      return data is Map
          ? data.map((key, value) => MapEntry(key.toString(), value))
          : const <String, dynamic>{};
    } catch (_) {
      return const <String, dynamic>{};
    }
  }

  static void _merge(Map<String, dynamic> data) {
    if (data.isEmpty) return;
    _values = <String, dynamic>{..._values, ...data};
    if (data.containsKey('show_debug')) {
      final flag = data['show_debug'];
      _configShowDebug =
          flag == true || flag == 1 || flag == 'true' || flag == '1';
    }
  }
}

import 'dart:async';

import 'package:flutter/services.dart';

/// 原生层门面：BLE / HID / 音频全部通过这里调度。
class NativeBridge {
  NativeBridge._();

  static final NativeBridge instance = NativeBridge._();

  static const MethodChannel _method = MethodChannel('szvoxtap/native');
  static const EventChannel _events = EventChannel('szvoxtap/events');

  Stream<Map<String, dynamic>>? _eventStream;

  Stream<Map<String, dynamic>> get events =>
      _eventStream ??= _events.receiveBroadcastStream().map(_asMap);

  static Map<String, dynamic> _asMap(dynamic raw) {
    if (raw is Map) {
      return raw.map((key, value) => MapEntry(key.toString(), value));
    }
    return <String, dynamic>{};
  }

  Future<T?> invoke<T>(String method, [Map<String, dynamic>? args]) async {
    try {
      return await _method.invokeMethod<T>(method, args);
    } on PlatformException catch (error) {
      throw NativeException('$method: ${error.code} ${error.message ?? ''}');
    } on MissingPluginException {
      throw NativeException('$method: 原生插件未注册（是否在 Android 上运行？）');
    }
  }

  // ---- BLE ------------------------------------------------------
  Future<void> bleStart(String deviceName) =>
      invoke<void>('ble.start', {'name': deviceName});

  Future<void> bleStop() => invoke<void>('ble.stop');

  Future<void> bleSend(Uint8List data) =>
      invoke<void>('ble.send', {'data': data});

  // ---- HID ------------------------------------------------------
  Future<bool> hidRegister() async =>
      await invoke<bool>('hid.register') ?? false;

  Future<void> hidUnregister() => invoke<void>('hid.unregister');

  Future<void> hidMove(int dx, int dy) =>
      invoke<void>('hid.move', {'dx': dx, 'dy': dy});

  Future<void> hidScroll(int delta) =>
      invoke<void>('hid.scroll', {'delta': delta});

  Future<void> hidButton(String button, bool down) =>
      invoke<void>('hid.button', {'button': button, 'down': down});

  Future<bool> hidMacroKey(String macro) async =>
      await invoke<bool>('hid.macro', {'macro': macro}) ?? false;

  /// 'bt' | 'tcp' | 'none'
  Future<String> inputChannel() async =>
      await invoke<String>('input.channel') ?? 'none';

  /// 把文字发到电脑端（注入到当前光标处）
  Future<bool> textSend(String text) async =>
      await invoke<bool>('text.send', {'text': text}) ?? false;

  /// 发一条 CTRL 控制指令给电脑端（JSON 字符串，如光标回传/回中）
  Future<bool> ctrlSend(String json) async =>
      await invoke<bool>('ctrl.send', {'json': json}) ?? false;

  // ---- 音频 -----------------------------------------------------
  Future<bool> audioStart({int mode = 3}) async =>
      await invoke<bool>('audio.start', {'mode': mode}) ?? false;

  Future<void> audioStop() => invoke<void>('audio.stop');

  // ---- 设置 -----------------------------------------------------
  Future<void> setMode(int mode) => invoke<void>('mode.set', {'mode': mode});
}

class NativeException implements Exception {
  NativeException(this.message);

  final String message;

  @override
  String toString() => 'NativeException: $message';
}

import 'dart:async';

import 'package:flutter/services.dart';

import 'weak_net.dart';

/// 原生层门面：BLE / HID / 音频全部通过这里调度。
class NativeBridge {
  NativeBridge._();

  static final NativeBridge instance = NativeBridge._();

  static const MethodChannel _method = MethodChannel('szvoxtap/native');
  static const EventChannel _events = EventChannel('szvoxtap/events');

  Stream<Map<String, dynamic>>? _eventStream;

  /// 当前输入模式，随每个输入包以 `m` 字段下发给电脑端。
  String _inputMode = 'touchpad';

  /// 指针帧序号/累计位移：move 包附带 ps/ax/ay，供电脑端做弱网缓存校验。
  final PointerFrame _pointerFrame = PointerFrame();

  /// 重连/暂停恢复后重置帧序号与累计位移，避免旧累计值被当成丢包缺口。
  void resetPointerFrame() => _pointerFrame.reset();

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

  /// 静默保活基础服务（HID 注册 / BLE 广播）：权限未授予时不弹框、返回 false
  Future<bool> baseEnsure() async =>
      await invoke<bool>('base.ensure') ?? false;

  // ---- BLE ------------------------------------------------------
  /// [silent] 为 true 时不弹系统权限框：未授权直接返回。
  Future<void> bleStart(String deviceName, {bool silent = false}) =>
      invoke<void>('ble.start', {'name': deviceName, 'silent': silent});

  Future<void> bleStop() => invoke<void>('ble.stop');

  Future<void> bleSend(Uint8List data) =>
      invoke<void>('ble.send', {'data': data});

  // ---- HID ------------------------------------------------------
  /// [silent] 为 true 时只在已授权时注册，不主动申请蓝牙权限。
  Future<bool> hidRegister({bool silent = false}) async =>
      await invoke<bool>('hid.register', {'silent': silent}) ?? false;

  Future<void> hidUnregister() => invoke<void>('hid.unregister');

  /// 记录当前输入模式（touchpad/airmouse/off），供输入包附加 `m` 字段。
  Future<void> inputMode(String mode) async {
    _inputMode = mode;
    await invoke<void>('input.mode', {'mode': mode});
  }

  Future<void> hidMove(int dx, int dy) => invoke<void>('hid.move', {
        'dx': dx,
        'dy': dy,
        'm': _inputMode,
        ..._pointerFrame.stamp(dx, dy),
      });

  Future<void> hidScroll(int delta, {bool horizontal = false}) => invoke<void>(
      'hid.scroll',
      {'delta': delta, 'horizontal': horizontal, 'm': _inputMode});

  /// 平滑滚动：像素增量（正方向与 hidScroll 正档位一致），由电脑端按系统做
  /// 像素级或折算档位的平滑滚动。
  Future<void> hidScrollPixels({required double px, required double py}) =>
      invoke<void>('hid.scrollPixels', {'px': px, 'py': py, 'm': _inputMode});

  Future<void> hidButton(String button, bool down) =>
      invoke<void>('hid.button', {'button': button, 'down': down});

  Future<bool> hidMacroKey(String macro) async =>
      await invoke<bool>('hid.macro', {'macro': macro}) ?? false;

  /// 'bt' | 'tcp' | 'none'
  Future<String> inputChannel() async =>
      await invoke<String>('input.channel') ?? 'none';

  /// 触控板语义手势：TCP 下交给电脑端翻译，蓝牙 HID 下按 mode 发快捷键。
  /// [mode] 是系统模式（mac/win），`m` 才是输入模式。
  Future<bool> inputGesture(String action, {String mode = 'mac'}) async =>
      await invoke<bool>('input.gesture',
          {'action': action, 'mode': mode, 'm': _inputMode}) ?? false;

  /// 把文字发到电脑端（注入到当前光标处）
  Future<bool> textSend(String text) async =>
      await invoke<bool>('text.send', {'text': text}) ?? false;

  /// 发一条 CTRL 控制指令给电脑端（JSON 字符串，如光标回传/回中）
  Future<bool> ctrlSend(String json) async =>
      await invoke<bool>('ctrl.send', {'json': json}) ?? false;

  // ---- 音频 -----------------------------------------------------
  Future<bool> audioStart({int mode = 3, bool alwaysOn = false}) async =>
      await invoke<bool>('audio.start',
          {'mode': mode, 'alwaysOn': alwaysOn}) ?? false;

  Future<void> audioStop() => invoke<void>('audio.stop');

  Future<void> audioSetAlwaysOn(bool on) =>
      invoke<void>('audio.always_on', {'on': on});

  // ---- 触感反馈 -------------------------------------------------
  /// 自定义强度/节奏的震动反馈：durations / amplitudes 为等长的分段波形
  /// （amplitudes 0=静音间隔、-1=系统默认幅度、1~255=指定幅度）。
  Future<bool> haptic({
    required List<int> durations,
    required List<int> amplitudes,
  }) async =>
      await invoke<bool>('haptic', {
        'durations': durations,
        'amplitudes': amplitudes,
      }) ??
      false;

  // ---- 设置 -----------------------------------------------------
  /// 用系统浏览器打开外部链接（仅 http/https）；无法打开时抛出 NativeException。
  Future<bool> openUrl(String url) async =>
      await invoke<bool>('open.url', {'url': url}) ?? false;

  Future<void> setMode(int mode) => invoke<void>('mode.set', {'mode': mode});

  // ---- 应用更新 -------------------------------------------------
  /// 应用缓存目录（保存下载的更新 APK）。
  Future<String> updateCacheDir() async =>
      await invoke<String>('update.cacheDir') ?? '';

  /// 拉起系统安装器安装 APK；返回 'started' 或 'need_permission'。
  Future<String> installApk(String path) async =>
      await invoke<String>('update.install', {'path': path}) ?? '';
}

class NativeException implements Exception {
  NativeException(this.message);

  final String message;

  @override
  String toString() => 'NativeException: $message';
}

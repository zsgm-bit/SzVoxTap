import 'dart:async';

import 'package:flutter/foundation.dart';

import '../services/native_bridge.dart';

/// 触控板与宏键：经典蓝牙 HID（免驱）。
class HidService extends ChangeNotifier {
  HidService._() {
    _sub = NativeBridge.instance.events.listen(_onEvent);
  }

  static final HidService instance = HidService._();

  StreamSubscription<Map<String, dynamic>>? _sub;
  bool _enabled = true;      // 用户开关（默认开）
  bool _registered = false;
  bool _hostConnected = false;
  String _message = '未注册';
  double _pointerSensitivity = 2.5;
  String _channel = 'none';  // bt / tcp / none

  bool get enabled => _enabled;
  bool get registered => _registered;
  bool get hostConnected => _hostConnected;
  String get message => _message;
  double get pointerSensitivity => _pointerSensitivity;

  /// 实际生效的输入通道：bt（蓝牙 HID）/ tcp（IP 直连、USB 网络）/ none
  String get channel => _channel;

  /// 有任一输入通道可用即可操作触控板与宏键
  bool get ready => _enabled && _channel != 'none';

  /// 向原生查询当前输入通道并刷新（传输层变化后调用）
  Future<void> refreshChannel() async {
    final c = await NativeBridge.instance.inputChannel();
    if (c != _channel) {
      _channel = c;
      notifyListeners();
    }
  }

  void _onEvent(Map<String, dynamic> event) {
    if (event['type'] != 'hid') {
      return;
    }
    switch (event['state']) {
      case 'registered':
        _registered = true;
        _message = 'HID 已注册，等待电脑连接';
        break;
      case 'connected':
        _hostConnected = true;
        _message = '电脑已接管鼠标键盘';
        break;
      case 'disconnected':
        _hostConnected = false;
        _message = '电脑断开 HID（请重新配对）';
        break;
      case 'error':
        _message = event['message']?.toString() ?? 'HID 错误';
        break;
    }
    notifyListeners();
    refreshChannel();
  }

  void setSensitivity(double value) {
    _pointerSensitivity = value.clamp(0.3, 3.0);
    notifyListeners();
  }

  /// 用户开关：关掉就自动 unregister，再开自动 register。
  Future<void> setEnabled(bool v) async {
    if (_enabled == v) return;
    _enabled = v;
    if (v) {
      await register();
    } else {
      await unregister();
    }
    notifyListeners();
  }

  Future<void> register() async {
    final ok = await NativeBridge.instance.hidRegister();
    _registered = ok;
    _message = ok ? 'HID 已注册' : 'HID 注册失败（需先在系统蓝牙里配对电脑）';
    notifyListeners();
    refreshChannel();
  }

  Future<void> unregister() async {
    await NativeBridge.instance.hidUnregister();
    _registered = false;
    _hostConnected = false;
    _message = 'HID 已注销';
    notifyListeners();
    refreshChannel();
  }

  /// 触控板相对位移，输入为屏幕像素增量。
  Future<void> move(double dx, double dy) async {
    if (!_enabled) return;
    // 蓝牙 HID 单次最大 ±127，拆成多段发送（网络通道同样适用）
    var remainX = (dx * _pointerSensitivity).round();
    var remainY = (dy * _pointerSensitivity).round();
    while (remainX != 0 || remainY != 0) {
      final stepX = remainX.clamp(-127, 127);
      final stepY = remainY.clamp(-127, 127);
      await NativeBridge.instance.hidMove(stepX, stepY);
      remainX -= stepX;
      remainY -= stepY;
    }
  }

  /// 飞鼠等「已经算好像素」的场景：不再乘灵敏度，直接按段发出。
  Future<void> moveRaw(int dx, int dy) async {
    if (!_enabled) return;
    var remainX = dx;
    var remainY = dy;
    while (remainX != 0 || remainY != 0) {
      final stepX = remainX.clamp(-127, 127);
      final stepY = remainY.clamp(-127, 127);
      await NativeBridge.instance.hidMove(stepX, stepY);
      remainX -= stepX;
      remainY -= stepY;
    }
  }

  Future<void> scroll(double dy) async {
    if (!_enabled) return;
    final notches = (-dy / 40).round().clamp(-10, 10);
    if (notches != 0) {
      await NativeBridge.instance.hidScroll(notches);
    }
  }

  Future<void> button(String name, bool down) async {
    if (!_enabled) return;
    await NativeBridge.instance.hidButton(name, down);
  }

  Future<bool> macroKey(String macro) async {
    if (!_enabled) return false;
    return NativeBridge.instance.hidMacroKey(macro);
  }

  @override
  void dispose() {
    _sub?.cancel();
    super.dispose();
  }
}

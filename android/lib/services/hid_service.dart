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

  // 触控板亚像素余量：慢速移动时不足 1px 的增量累积到下次一起发
  double _resX = 0;
  double _resY = 0;

  bool get enabled => _enabled;
  bool get registered => _registered;
  bool get hostConnected => _hostConnected;
  String get message => _message;
  double get pointerSensitivity => _pointerSensitivity;

  /// 实际生效的输入通道：bt（蓝牙 HID）/ tcp（IP 直连、USB 网络）/ none
  String get channel => _channel;

  /// 有任一输入通道可用即可操作触控板与宏键
  bool get ready => _enabled && _channel != 'none';

  /// 通道感知的一句话状态。
  ///
  /// TCP 链路（USB / Wi-Fi）下输入根本不经过蓝牙 HID，此时把「HID 注册被拒绝」
  /// 摆在设置页最显眼的位置会让人以为触控板坏了——实际触控板走的是 TCP。
  String get statusText {
    if (!_enabled) return '已关闭';
    switch (_channel) {
      case 'tcp':
        return 'TCP 直连 · 触控板与快捷键可用';
      case 'bt':
        return _hostConnected ? '蓝牙 HID 已接管' : '蓝牙 HID 已注册，等待电脑连接';
      default:
        // 未连电脑时才需要看 HID 注册的具体报错
        return _message;
    }
  }

  /// 向原生查询当前输入通道并刷新（传输层变化后调用）
  Future<void> refreshChannel() async {
    final c = await NativeBridge.instance.inputChannel();
    if (c != _channel) {
      _channel = c;
      resetPointerRemainder();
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
  ///
  /// 慢速拖动时单个事件的增量往往不足 1 像素，若每次都 `round()` 再发送，
  /// 小数部分会被反复丢弃——表现为「手指在慢慢移，箭头却一顿一顿地跳」。
  /// 这里把不足一像素的余量累积下来，攒够 1px 再发，慢速移动即变连续。
  Future<void> move(double dx, double dy) async {
    if (!_enabled) return;
    _resX += dx * _pointerSensitivity;
    _resY += dy * _pointerSensitivity;
    // 取整数部分发出去，小数部分留到下次（因此余量恒在 (-1,1) 内）
    var remainX = _resX.truncate();
    var remainY = _resY.truncate();
    _resX = (_resX - remainX).clamp(-1.0, 1.0);
    _resY = (_resY - remainY).clamp(-1.0, 1.0);
    // 蓝牙 HID 单次最大 ±127，拆成多段发送（网络通道同样适用）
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

  /// 丢弃未发出的亚像素余量（切换连接/关开关时调用，避免残量突然生效）
  void resetPointerRemainder() {
    _resX = 0;
    _resY = 0;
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

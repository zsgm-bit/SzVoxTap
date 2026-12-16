import 'dart:async';

import 'package:flutter/foundation.dart';

import '../protocol.dart';
import 'native_bridge.dart';

enum BleState { idle, advertising, connected, error }

/// BLE 外设状态：广播、连接、MTU，以及控制包发送。
class BleService extends ChangeNotifier {
  BleService._() {
    _sub = NativeBridge.instance.events.listen(_onEvent);
  }

  static final BleService instance = BleService._();

  static const String deviceName = 'szVoxTap';

  StreamSubscription<Map<String, dynamic>>? _sub;
  BleState _state = BleState.idle;
  int _mtu = 23;
  String _message = '未启动';
  String? _peer;
  int _ctrlSeq = 0;

  BleState get state => _state;
  int get mtu => _mtu;
  String get message => _message;
  String? get peer => _peer;
  bool get connected => _state == BleState.connected;

  void _onEvent(Map<String, dynamic> event) {
    if (event['type'] != 'ble') {
      return;
    }
    switch (event['state']) {
      case 'advertising':
        _state = BleState.advertising;
        _message = 'BLE 广播中（等电脑端伴生应用连接发语音）';
        break;
      case 'connected':
        _state = BleState.connected;
        _peer = event['address']?.toString();
        _mtu = (event['mtu'] as num?)?.toInt() ?? 23;
        _message = 'BLE 已连接 ${_peer ?? ''}（MTU $_mtu）';
        break;
      case 'disconnected':
        _state = BleState.advertising;
        _peer = null;
        _message = 'BLE 连接断开，继续广播';
        break;
      case 'error':
        _state = BleState.error;
        _message = event['message']?.toString() ?? 'BLE 错误';
        break;
    }
    notifyListeners();
  }

  Future<void> startAdvertising({bool silent = false}) async {
    await NativeBridge.instance.bleStart(deviceName, silent: silent);
  }

  Future<void> stop() async {
    await NativeBridge.instance.bleStop();
    _state = BleState.idle;
    _message = '已停止广播';
    notifyListeners();
  }

  Future<void> send(Uint8List data) async {
    if (!connected) {
      return;
    }
    await NativeBridge.instance.bleSend(data);
  }

  Future<void> sendCtrl(String cmd, {int? mode}) async {
    _ctrlSeq = (_ctrlSeq + 1) & 0xFFFF;
    await send(packCtrl({'cmd': cmd, 'mode': ?mode}, seq: _ctrlSeq));
  }

  Future<void> sendMacro(String name) async {
    _ctrlSeq = (_ctrlSeq + 1) & 0xFFFF;
    await send(packMacro(name, seq: _ctrlSeq));
  }

  @override
  void dispose() {
    _sub?.cancel();
    super.dispose();
  }
}

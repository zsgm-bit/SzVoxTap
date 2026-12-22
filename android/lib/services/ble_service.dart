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
        _message = 'BLE 广播中（单次限时 60 秒，到点自动停止）';
        break;
      case 'connected':
        _state = BleState.connected;
        _peer = event['address']?.toString();
        _mtu = (event['mtu'] as num?)?.toInt() ?? 23;
        _message = 'BLE 已连接 ${_peer ?? ''}（MTU $_mtu）';
        break;
      case 'disconnected':
        // 硬规则：断开后不再自动广播/重连，回到空闲等用户显式重开
        _state = BleState.idle;
        _peer = null;
        _message = event['message']?.toString() ??
            '蓝牙连接已断开；不会自动重新广播，需要时请重新开启蓝牙模式';
        break;
      case 'stopped':
        // 单次广播窗口到期（或用户主动停止）：回到空闲，不自动续播
        _state = BleState.idle;
        _peer = null;
        _message = event['message']?.toString() ??
            '蓝牙广播已停止；需要时请重新开启蓝牙模式';
        break;
      case 'error':
        _state = BleState.error;
        _message = event['message']?.toString() ?? 'BLE 错误（已停止，不自动重试）';
        break;
    }
    notifyListeners();
  }

  /// 仅允许由用户显式切到蓝牙模式时调用：只广播一个有界窗口（60 秒）。
  Future<void> startAdvertising({bool silent = false}) async {
    await NativeBridge.instance.bleStart(deviceName, silent: silent);
  }

  Future<void> stop() async {
    await NativeBridge.instance.bleStop();
    _state = BleState.idle;
    _peer = null;
    _message = '已停止蓝牙广播';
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

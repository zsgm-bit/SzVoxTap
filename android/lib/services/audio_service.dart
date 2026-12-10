import 'dart:async';

import 'package:flutter/foundation.dart';

import 'ble_service.dart';
import 'native_bridge.dart';

/// 语音输入模式：一期只实现模式 3（音频流直传）。
enum VoiceMode {
  systemText(1, '模式 1 · 系统输入法文字', '接入无障碍/系统识别，发送 TEXT 包'),
  localAsr(2, '模式 2 · 手机本地识别', '本地 ASR 转文字后发送 TEXT 包'),
  audioStream(3, '模式 3 · 音频流直传', '手机只采集编码，电脑端识别（一期默认）');

  const VoiceMode(this.id, this.title, this.description);

  final int id;
  final String title;
  final String description;

  static VoiceMode fromId(int id) =>
      VoiceMode.values.firstWhere((mode) => mode.id == id, orElse: () => VoiceMode.audioStream);

  bool get available => this == VoiceMode.audioStream;
}

/// 录音状态：按住说话时由原生层采集、编码并通过 BLE 发送。
class AudioService extends ChangeNotifier {
  AudioService._() {
    _sub = NativeBridge.instance.events.listen(_onEvent);
  }

  static final AudioService instance = AudioService._();

  StreamSubscription<Map<String, dynamic>>? _sub;
  bool _recording = false;
  double _level = 0;
  VoiceMode _mode = VoiceMode.audioStream;
  String _status = '待机';
  bool _opusSupported = true;

  bool get recording => _recording;
  double get level => _level;
  VoiceMode get mode => _mode;
  String get status => _status;
  bool get opusSupported => _opusSupported;

  void _onEvent(Map<String, dynamic> event) {
    if (event['type'] != 'audio') {
      return;
    }
    switch (event['event']) {
      case 'level':
        _level = (event['value'] as num?)?.toDouble() ?? 0;
        notifyListeners();
        break;
      case 'started':
        _recording = true;
        _opusSupported = event['opus'] != false;
        _status = _opusSupported ? '录音中（Opus）' : '录音中（PCM 兜底）';
        notifyListeners();
        break;
      case 'stopped':
        _recording = false;
        _level = 0;
        _status = '待机';
        notifyListeners();
        break;
      case 'error':
        _recording = false;
        _status = event['message']?.toString() ?? '录音失败';
        notifyListeners();
        break;
    }
  }

  Future<void> setMode(VoiceMode mode) async {
    if (!mode.available) {
      return;
    }
    _mode = mode;
    await NativeBridge.instance.setMode(mode.id);
    notifyListeners();
  }

  Future<bool> start() async {
    if (_recording) {
      return false;
    }
    // 录音是纯本地行为，不依赖任何传输通道——没有 BLE/TCP 也能录。
    // 只是录了之后没地方发而已。
    final ok = await NativeBridge.instance.audioStart(mode: _mode.id);
    if (!ok) {
      _status = '录音启动失败（检查麦克风权限）';
      notifyListeners();
    }
    return ok;
  }

  Future<void> stop() async {
    if (!_recording) {
      return;
    }
    await NativeBridge.instance.audioStop();
  }

  @override
  void dispose() {
    _sub?.cancel();
    super.dispose();
  }
}

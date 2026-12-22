import 'dart:async';

import 'package:flutter/foundation.dart';

import 'app_settings.dart';
import 'native_bridge.dart';

/// 语音输入模式（编号按界面顺序 1→4；模式 2 为输入法自动发送，本地识别顺延为 3，
/// 音频流直传顺延为 4）。
enum VoiceMode {
  systemText(1, '模式 1 · 输入法手动发送', '转文字后停在输入框，点箭头发送'),
  imeAutoSend(2, '模式 2 · 输入法自动发送', '转文字后自动发到电脑'),
  localAsr(3, '模式 3 · 手机本地识别', '手机本地识别后发送'),
  audioStream(4, '模式 4 · 音频流直传', '手机采集，电脑识别');

  const VoiceMode(this.id, this.title, this.description);

  final int id;
  final String title;
  final String description;

  static VoiceMode fromId(int id) => VoiceMode.values.firstWhere(
    (mode) => mode.id == id,
    orElse: () => VoiceMode.audioStream,
  );

  /// 是否走「手机输入法出字」链路（TEXT 包发电脑）：模式 1 手动发送、模式 2 自动发送
  bool get isImeText =>
      this == VoiceMode.systemText || this == VoiceMode.imeAutoSend;

  bool get available =>
      this == VoiceMode.audioStream ||
      this == VoiceMode.systemText ||
      this == VoiceMode.imeAutoSend;
}

/// 语音输入只有三种互斥意图：
/// - hold：按住按钮期间录音，松手/取消立刻结束并发送；
/// - toggle：五指点按一次的「语音开关」，点一下开始、再点一下结束；
/// - alwaysOn：语音常开，持续分段识别直到显式关闭。
enum _VoiceIntent { none, hold, toggle, alwaysOn }

/// 录音状态机：按住说话 / 点按开关 / 语音常开，互斥且可安全应对
/// 权限弹窗、启动延迟中的松手、原生异常停止等竞态。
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

  _VoiceIntent _intent = _VoiceIntent.none;
  bool _starting = false;
  Future<void> _reconcileQueue = Future<void>.value();

  bool get recording => _recording;
  double get level => _level;
  VoiceMode get mode => _mode;
  String get status => _status;
  bool get opusSupported => _opusSupported;

  /// 按住说话中（手指仍按在按钮上）
  bool get holding => _intent == _VoiceIntent.hold;

  /// 语音常开：持续录音、电脑端边说边分句上屏，直到手动关闭。
  bool get alwaysOn => _intent == _VoiceIntent.alwaysOn;

  /// 是否有任意语音会话在进行（按住/点按/常开）
  bool get active => _intent != _VoiceIntent.none;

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
        debugPrint('语音：录音已启动（$_status）');
        notifyListeners();
        // 权限弹窗期间已经松手/取消：启动完成后立刻停掉，避免“幽灵录音”。
        if (_intent == _VoiceIntent.none) {
          unawaited(_reconcile());
        }
        break;
      case 'stopped':
        _recording = false;
        _level = 0;
        _status = '待机';
        debugPrint('语音：录音已停止');
        // 原生停止后意图也随之清空；若这次停止不是我们主动发起的，
        // 同步复位意图，避免界面继续显示「常开中」却已无音频。
        _intent = _VoiceIntent.none;
        notifyListeners();
        break;
      case 'error':
        _recording = false;
        _intent = _VoiceIntent.none;
        _level = 0;
        _status = event['message']?.toString() ?? '录音失败';
        debugPrint('语音：录音错误 - $_status');
        notifyListeners();
        break;
    }
  }

  Future<void> setMode(VoiceMode mode) async {
    if (!mode.available) {
      return;
    }
    if (_mode == mode) {
      // 已经是当前模式也要补一次通知，避免设置页选中态与首页底栏不同步
      notifyListeners();
      return;
    }
    _mode = mode;
    // 先通知界面刷新（设置页选中态 / 首页底栏 / 输入框提示立即变化），
    // 再落盘并同步原生；原生调用失败不能把界面卡在旧状态。
    notifyListeners();
    try {
      await AppSettings.instance.setVoiceMode(mode.id);
    } catch (_) {}
    try {
      await NativeBridge.instance.setMode(mode.id);
    } catch (_) {}
  }

  /// 冷启动恢复上次选的语音模式（在 AppSettings.load() 之后调用）。
  Future<void> restoreSavedMode() async {
    final saved = VoiceMode.fromId(AppSettings.instance.voiceMode);
    if (!saved.available) return;
    _mode = saved;
    await NativeBridge.instance.setMode(saved.id);
    notifyListeners();
  }

  // ------------------------------------------------------------ 输入意图
  /// 按住开始：只录音，不会因为按得久自动变成语音常开。
  Future<void> beginHold() async {
    if (_intent == _VoiceIntent.hold) return;
    // 常开/点按仍在进行时，按下按钮由界面负责结束；这里不叠加会话。
    if (_intent != _VoiceIntent.none) return;
    debugPrint('语音：长按开始');
    _intent = _VoiceIntent.hold;
    notifyListeners();
    await _reconcile();
  }

  /// 松手/取消：结束按住录音并让电脑端收尾本句。
  Future<void> endHold() async {
    if (_intent != _VoiceIntent.hold) return;
    debugPrint('语音：长按结束');
    _intent = _VoiceIntent.none;
    notifyListeners();
    await _reconcile();
  }

  /// 五指点按：普通语音开关（点一下开始，再点一下停止并发送识别）。
  Future<void> toggleVoice() async {
    debugPrint('语音：五指点按开关');
    if (_intent != _VoiceIntent.none) {
      await stopAll();
      return;
    }
    _intent = _VoiceIntent.toggle;
    notifyListeners();
    await _reconcile();
  }

  /// 五指双击：语音常开开关（持续录音、边说边分句上屏）。
  Future<void> toggleAlwaysOn() async {
    if (_intent == _VoiceIntent.alwaysOn) {
      await setAlwaysOn(false);
    } else {
      await setAlwaysOn(true);
    }
  }

  /// 开启/关闭语音常开。
  /// 开启时如果正在按住说话，会无缝升级为常开（不会中断录音）；
  /// 关闭时结束录音并让电脑端把已切出的句子收尾。
  Future<void> setAlwaysOn(bool on) async {
    debugPrint('语音：常开${on ? '开启' : '关闭'}');
    if (on) {
      if (_intent == _VoiceIntent.alwaysOn) return;
      _intent = _VoiceIntent.alwaysOn;
      notifyListeners();
      if (_recording) {
        // 正在录音：告诉电脑端把当前会话切到常开（不会重置录音）
        try {
          await NativeBridge.instance.audioSetAlwaysOn(true);
        } catch (_) {}
      }
      await _reconcile();
    } else {
      if (_intent != _VoiceIntent.alwaysOn) return;
      _intent = _VoiceIntent.none;
      notifyListeners();
      await _reconcile();
    }
  }

  /// 结束任意语音会话（常开/点按/按住）。
  Future<void> stopAll() async {
    if (_intent == _VoiceIntent.none && !_recording) return;
    debugPrint('语音：会话结束');
    _intent = _VoiceIntent.none;
    notifyListeners();
    await _reconcile();
  }

  // ------------------------------------------------------------ 原生同步
  /// 把原生录音状态同步到 [_intent]（串行队列，天然处理启动/停止竞态）。
  Future<void> _reconcile() {
    _reconcileQueue = _reconcileQueue
        .then((_) => _reconcileOnce())
        .catchError((_) {});
    return _reconcileQueue;
  }

  Future<void> _reconcileOnce() async {
    {
      final want = _intent != _VoiceIntent.none;
      if (want && !_recording && !_starting) {
        _starting = true;
        bool ok;
        try {
          ok = await NativeBridge.instance.audioStart(
            mode: _mode.id,
            alwaysOn: _intent == _VoiceIntent.alwaysOn,
          );
        } catch (_) {
          ok = false;
        }
        _starting = false;
        if (!ok) {
          if (_intent != _VoiceIntent.none) {
            _intent = _VoiceIntent.none;
            _status = '录音启动失败（检查麦克风权限）';
            debugPrint('语音：$_status');
            notifyListeners();
          }
          return;
        }
        _recording = true;
        if (_status == '待机') {
          _status = _opusSupported ? '录音中（Opus）' : '录音中（PCM 兜底）';
        }
        notifyListeners();
        if (_intent == _VoiceIntent.alwaysOn) {
          try {
            await NativeBridge.instance.audioSetAlwaysOn(true);
          } catch (_) {}
        }
        return;
      }
      if (!want && _recording) {
        _recording = false;
        _level = 0;
        _status = '待机';
        notifyListeners();
        try {
          await NativeBridge.instance.audioStop();
        } catch (_) {}
      }
    }
  }

  @override
  void dispose() {
    _sub?.cancel();
    super.dispose();
  }
}

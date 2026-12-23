import 'dart:async';
import 'dart:convert';

import 'package:flutter/foundation.dart';

import 'air_mouse.dart';
import 'app_settings.dart';
import 'ble_service.dart';
import 'cursor_link.dart';
import 'hid_service.dart';
import 'haptic_service.dart';
import 'input_mode.dart';
import 'link_quality.dart';
import 'native_bridge.dart';

/// 统一传输层：BLE GATT 或 TCP/IP（局域网暴力 / 互联网）。
enum Transport { ble, tcp }

class TransportService extends ChangeNotifier {
  TransportService._() {
    // 原生事件在 Activity 重建 / EventSink 未注册时会丢，
    // 这里再以 700ms 轮询原生真实状态兜底，主页状态灯不会滞留。
    _pollTimer = Timer.periodic(const Duration(milliseconds: 700), (_) {
      unawaited(_pollStatus());
    });
    // 端到端时延测量：每 600ms 发一次 ping，电脑端原样回 pong。
    // 200ms 内没回 pong 即视为断连并立即提醒/强制重连（现场弱网要求）。
    _pingTimer = Timer.periodic(const Duration(milliseconds: 600), (_) {
      if (_tcpListening) unawaited(_ping());
    });
    InputModeController.instance.addListener(_onInputModeChanged);
  }
  static final TransportService instance = TransportService._();

  /// Opus 一帧的时长（毫秒）：端到端里最大的一块固定延迟
  static const opusFrameMs = 20;

  /// 电脑端解码 + 注入的固定预算（毫秒），实测 2ms 上下
  static const pcDecodeMs = 2;

  /// 默认网络模式（TCP）；只有用户明确切到「蓝牙 BLE」后才启用蓝牙，
  /// 非蓝牙模式下不做任何 HID 注册 / BLE 广播。
  Transport _transport = Transport.tcp;
  bool _tcpListening = false;
  String? _tcpAddress;
  String? _tcpMode;
  int _tcpPort = 5005;
  String? _tcpError;
  Timer? _pollTimer;
  bool _polling = false;
  bool _keepAliveOn = false;
  Timer? _kaOnTimer;
  Timer? _kaOffTimer;
  Timer? _pingTimer;
  int? _latencyMs;

  /// 最近一次「意外断开」的原因与事件序号（UI 据此立刻弹提醒）。
  String? _disconnectReason;
  int _disconnectEventSeq = 0;
  String? get disconnectReason => _disconnectReason;
  int get disconnectEventSeq => _disconnectEventSeq;

  /// 弱网判定：200ms 内无 pong 即视为断连（现场要求「超过 200+ms 即视为断连」）。
  static const pingTimeoutMs = 200;
  final LinkQualityTracker _linkTracker = LinkQualityTracker();
  LinkQuality _quality = LinkQuality.good;
  int? _pingSentAt;
  Timer? _pingTimeout;
  bool _lastPointerPaused = false;

  /// 电脑端控制指令串行队列：profile / keymap 等多条指令紧挨着到达，
  /// 必须按到达顺序依次落地，不能让后到的 keymap 被更耗时的 profile 覆盖。
  Future<void> _ctrlChain = Future<void>.value();

  /// 当前链路质量等级（带 3 升 / 5 降滞回）。
  LinkQuality get linkQuality => _quality;

  /// 端到端时延（毫秒），测不到时为 null（蓝牙通道 / 未连接）
  ///
  /// 组成：采集一帧 Opus（20ms）+ 半程网络 RTT + 电脑端解码注入（约 2ms）。
  /// 半程 RTT 由 ping/pong 实测，不是写死的常数。
  int? get latencyMs => _latencyMs;

  Transport get transport => _transport;

  /// 是否处于蓝牙模式：仅此时允许 HID 注册与 BLE 广播等一切蓝牙活动。
  bool get bluetoothMode => _transport == Transport.ble;
  bool get tcpListening => _tcpListening;

  /// 与电脑的 TCP 链路是否就绪（IP 直连 / USB 网络）
  bool get tcpConnected => _tcpListening;
  String? get tcpAddress => _tcpAddress;
  String? get tcpMode => _tcpMode;
  int get tcpPort => _tcpPort;
  String? get tcpError => _tcpError;

  /// 连接期间挂前台服务保活（connectedDevice），断开就撤掉。
  ///
  /// 必须做去抖 + 二次确认，原因有两个：
  ///  1) 连接状态由「事件回调」和「700ms 轮询」两路更新，短时间会互相打架；
  ///  2) Android 对 startForegroundService 有 5s 期限——服务刚起来就被
  ///     stopService，AMS 会判定「等前台超时」并抛 RemoteServiceException
  ///     直接把进程带崩。
  /// 所以：起之前确认真的连着，停之前确认真的断了，且停止至少延后 4s。
  void _scheduleKeepAlive(bool wanted) {
    if (wanted) {
      _kaOffTimer?.cancel();
      _kaOffTimer = null;
      if (_keepAliveOn || _kaOnTimer != null) return;
      _kaOnTimer = Timer(const Duration(milliseconds: 250), () async {
        _kaOnTimer = null;
        if (!await _tcpReallyConnected()) return;
        await _applyKeepAlive(true);
      });
    } else {
      if (!_keepAliveOn) return;
      _kaOffTimer?.cancel();
      _kaOffTimer = Timer(const Duration(seconds: 4), () async {
        _kaOffTimer = null;
        if (await _tcpReallyConnected()) return;
        await _applyKeepAlive(false);
      });
    }
  }

  Future<bool> _tcpReallyConnected() async {
    try {
      return await NativeBridge.instance.invoke<bool>('tcp.connected') ?? false;
    } catch (_) {
      return false;
    }
  }

  Future<void> _applyKeepAlive(bool wanted) async {
    if (wanted == _keepAliveOn) return;
    _keepAliveOn = wanted;
    try {
      final ok = await NativeBridge.instance.invoke<bool>(
        wanted ? 'keepalive.start' : 'keepalive.stop',
      );
      if (wanted && ok == false) _keepAliveOn = false; // 没起来就允许重试
    } catch (_) {
      _keepAliveOn = !wanted;
    }
  }

  /// 从后台回到前台时调用：链路还在就只刷状态，断了就自动重连。
  Future<void> ensureConnected() async {
    // 蓝牙模式下不做 TCP 自动重连，避免把用户主动选择的蓝牙模式切走。
    if (bluetoothMode) return;
    await refreshStatus();
    if (_tcpListening) {
      _scheduleKeepAlive(true);
      return;
    }
    await autoReconnect();
  }

  /// 主动拉一次原生状态（息屏唤醒、回到前台时用）
  Future<void> refreshStatus() async {
    await _pollStatus();
    await HidService.instance.refreshChannel();
  }

  Future<void> _pollStatus() async {
    if (_polling) return;
    _polling = true;
    try {
      final connected =
          await NativeBridge.instance.invoke<bool>('tcp.connected') ?? false;
      if (connected != _tcpListening) {
        _tcpListening = connected;
        if (!connected) {
          _tcpAddress = null;
          _tcpMode = null;
          _latencyMs = null;
          CursorLink.instance.reset();
          _onLinkLost(reason: '与电脑的连接已断开');
        }
        _tcpError = null;
        _scheduleKeepAlive(connected);
        notifyListeners();
      }
      await HidService.instance.refreshChannel();
    } catch (_) {
      // 原生未就绪（热重载/模拟器）时保持上次状态，不误报断开
    } finally {
      _polling = false;
    }
  }

  /// 发一次 ping，电脑端会原样回 pong（带同一个 t）。
  ///
  /// 上一发还没回来之前不叠加；超过 [pingTimeoutMs] 没 pong 就算一次丢包。
  Future<void> _ping() async {
    if (!_tcpListening) return;
    final now = DateTime.now().millisecondsSinceEpoch;
    final pending = _pingSentAt;
    if (pending != null) {
      if (now - pending < pingTimeoutMs) return;
      _notePingLoss(pending);
    }
    _pingSentAt = now;
    _pingTimeout?.cancel();
    _pingTimeout = Timer(
      const Duration(milliseconds: pingTimeoutMs),
      () => _notePingLoss(now),
    );
    try {
      await NativeBridge.instance.ctrlSend(
        jsonEncode({'cmd': 'ping', 't': now}),
      );
    } catch (_) {
      _notePingLoss(now);
    }
  }

  void _notePingLoss(int t) {
    if (_pingSentAt != t) return;
    _pingSentAt = null;
    _pingTimeout?.cancel();
    _pingTimeout = null;
    _linkTracker.noteLoss();
    _refreshQuality();
    // 超过 200ms 没收到 pong：立刻按断连处理并强制重连，不等 TCP 慢慢超时。
    if (_tcpListening) unawaited(_forceReconnect('响应超时（>200ms）'));
  }

  /// 立即让原生层关闭当前 socket 并快速补连（不等待默认退避）。
  Future<void> _forceReconnect(String reason) async {
    try {
      await NativeBridge.instance.invoke<void>('tcp.reconnect', {
        'reason': reason,
      });
    } catch (_) {}
  }

  /// 手动「刷新重连」：刷新局域网发现 + 立即重连/切换目标。
  ///
  /// 无论当前是否连着都重新建立一次连接，确认链路真实可用；
  /// 原生 reconnect 会关闭旧 socket 并唤醒快速重连循环。
  Future<void> manualRefreshReconnect({String? code}) async {
    if (bluetoothMode) await select(Transport.tcp);
    if (code != null && code.isNotEmpty) {
      final started = await NativeBridge.instance.invoke<bool>(
        'tcp.connectCode', {'code': code},
      );
      if (started != true) return;
      await _forceReconnect('手动切换设备');
      return;
    }
    await refreshStatus();
    await _forceReconnect('手动刷新重连');
    await Future<void>.delayed(const Duration(milliseconds: 400));
    if (!_tcpListening) await autoReconnect();
  }

  /// 链路状态迁移的触觉反馈：只覆盖三个瞬间，程度变化不追加震动。
  void _hapticForTransition(LinkQuality prev, LinkQuality next) {
    final haptic = HapticService.instance;
    if (prev == LinkQuality.good &&
        (next == LinkQuality.weak || next == LinkQuality.severe)) {
      unawaited(haptic.linkFeedback('enterWeak'));
    } else if (next == LinkQuality.severe &&
               prev != LinkQuality.severe) {
      unawaited(haptic.linkFeedback('disconnected'));
    } else if (prev == LinkQuality.recovering &&
               next == LinkQuality.good) {
      unawaited(haptic.linkFeedback('recovered'));
    }
  }

  /// 链路质量变化：通知电脑端；severe 时暂停指针并发 link.pause。
  void _refreshQuality() {
    final next = _linkTracker.evaluate();
    if (next == _quality) return;
    final prev = _quality;
    _quality = next;
    _hapticForTransition(prev, next);
    // 轻/中度弱网：拉长触控板与飞鼠的合并节拍（位移总量守恒、包数更少）；
    // good/severe 恢复原节拍（severe 另有指针暂停闸门）。
    HidService.instance.applyLinkQuality(next);
    AirMouse.instance.applyLinkQuality(next);
    notifyListeners();
    unawaited(_sendLinkState());
    if (next == LinkQuality.severe) {
      InputModeController.instance.pausePointer('弱网');
      unawaited(_sendCtrl(const {'cmd': 'link.pause', 'reason': '弱网'}));
    } else if (InputModeController.instance.pointerPaused) {
      // 弱网/断连恢复后自动恢复指针，不需要用户在横幅上手动确认。
      InputModeController.instance.autoResumePointer();
    }
  }

  void _onInputModeChanged() {
    final paused = InputModeController.instance.pointerPaused;
    // 暂停时的 link.state 由 _refreshQuality / _onLinkLost 发，这里只补恢复。
    if (_lastPointerPaused && !paused) unawaited(_sendLinkState());
    _lastPointerPaused = paused;
  }

  Future<bool> _sendLinkState() => _sendCtrl({
    'cmd': 'link.state',
    'quality': _quality.name,
    'paused': InputModeController.instance.pointerPaused,
    // 分层 Tooltip 用的链路指标；电脑端只做展示，不参与判定。
    'rtt': _linkTracker.lastRtt?.round() ?? 0,
    'jitter': _linkTracker.jitter.round(),
    'loss': (_linkTracker.lossRate * 100).round(),
    // 恢复确认进度（0~1）与可读文本，供「恢复确认中」显示。
    'recoverProgress': _linkTracker.recoverProgress,
    'recoverText': _linkTracker.recoverProgressText,
    'profile': _linkTracker.profile.name,
    // 已自动释放的输入项（断连/严重弱网时电脑端释放），供 Tooltip 列出。
    'released': const <String>[],
  });

  Future<bool> _sendCtrl(Map<String, dynamic> payload) async {
    try {
      return await NativeBridge.instance.ctrlSend(jsonEncode(payload));
    } catch (_) {
      return false;
    }
  }

  /// 把触控板当前 MAC/WIN 模式同步给电脑端（连上时与切换时调用）。
  Future<void> syncPlatformMode() async {
    if (!_tcpListening) return;
    try {
      await NativeBridge.instance.ctrlSend(
        jsonEncode({
          'cmd': 'platform',
          'mode': AppSettings.instance.platformMode,
        }),
      );
    } catch (_) {
      // 模式仅用于状态与提示，发送失败不影响手势
    }
  }

  /// 链路断掉时统一的收尾：飞鼠必须停，不能让它在重连后自己又活过来。
  ///
  /// 用户要求「重连后飞鼠保持关闭、要手动开」——如果只靠界面置灰而
  /// `AirMouse.active` 还是 true，重连瞬间就会朝电脑发陀螺仪位移。
  void _onLinkLost({String? reason, bool manual = false}) {
    _latencyMs = null;
    if (!manual) {
      _disconnectReason = reason ?? '与电脑的连接已断开';
      _disconnectEventSeq++;
    }
    _pingSentAt = null;
    _pingTimeout?.cancel();
    _pingTimeout = null;
    _linkTracker.reset(toGood: true);
    // 新连接将从 ps=1/ax=0 重新计数，旧累计值不能带进新会话。
    NativeBridge.instance.resetPointerFrame();
    // 断链后飞鼠必须保持关闭，重连要用户手动再开（controller 是唯一真源）。
    if (InputModeController.instance.mode == InputMode.airmouse) {
      InputModeController.instance.select(InputMode.touchpad);
    }
    InputModeController.instance.pausePointer('链路断开');
    if (_quality != LinkQuality.severe) {
      _quality = LinkQuality.severe;
      notifyListeners();
    }
    unawaited(_sendLinkState());
    unawaited(_sendCtrl(const {'cmd': 'link.pause', 'reason': '链路断开'}));
    unawaited(CursorLink.instance.stopWatch());
  }

  /// 设置监听端口（下次启动生效）
  void setTcpPort(int port) {
    if (port >= 1024 && port <= 65535) {
      _tcpPort = port;
      notifyListeners();
    }
  }

  Future<Result> select(Transport t) async {
    final wasBluetooth = bluetoothMode;
    _transport = t;
    HidService.instance.setBluetoothMode(t == Transport.ble);
    notifyListeners();
    await NativeBridge.instance.invoke<void>('transport.select', {
      'transport': t.name,
    });
    if (t == Transport.ble) {
      // 硬规则（写死）：只有用户显式切到蓝牙模式这一次才启动：
      // BLE 广播一个有界窗口（最多 60 秒，到点/断开即停不续播）；
      // HID 只做一次注册/连接尝试，失败不自动重试。不做任何后台周期重试。
      final ble = BleService.instance;
      if (ble.state == BleState.idle || ble.state == BleState.error) {
        try {
          await ble.startAdvertising(silent: false);
        } catch (_) {}
      }
      final hid = HidService.instance;
      if (hid.enabled && (!hid.registered || !hid.hostConnected)) {
        try {
          await hid.register(silent: true);
        } catch (_) {}
      }
    } else if (wasBluetooth) {
      // 离开蓝牙模式：立即停止 BLE 广播并注销 HID，蓝牙不再有任何活动。
      await _stopBluetooth();
    }
    // TCP 模式：电脑是 Server，手机是 Client——不在此处自动启动监听
    // 用户在设置页手动贴连接码后点"连接"按钮会调 tcp.connectCode
    return Result.ok();
  }

  /// 离开蓝牙模式时彻底停止蓝牙相关服务（BLE 广播 + HID 注册/后台看门狗）。
  Future<void> _stopBluetooth() async {
    HidService.instance.setBluetoothMode(false);
    try {
      await BleService.instance.stop();
    } catch (_) {}
    try {
      await HidService.instance.unregister();
    } catch (_) {}
  }

  Future<void> stopTcp() async {
    await NativeBridge.instance.invoke<void>('tcp.stop');
    _scheduleKeepAlive(false);
    _tcpListening = false;
    _tcpAddress = null;
    _tcpMode = null;
    _tcpError = null;
    _onLinkLost(manual: true);
    notifyListeners();
    await HidService.instance.refreshChannel();
  }

  /// 用连接码连接电脑，并等待真正连上（默认最多 6s）。
  /// 返回 false 表示连接码无效或超时没连上。
  Future<bool> connectAndWait(
    String code, {
    Duration timeout = const Duration(seconds: 10),
    bool force = false,
  }) async {
    // 扫码/连接码走 TCP：若当前在蓝牙模式，先退出蓝牙模式并停止 BLE/HID。
    if (bluetoothMode) {
      await select(Transport.tcp);
    }
    if (_tcpListening && !force) return true;
    if (_tcpListening) {
      // 切换电脑：先断开旧目标，避免事件尚未到达时误判「已连上」
      await _forceReconnect('切换设备');
      await Future<void>.delayed(const Duration(milliseconds: 150));
      _tcpListening = false;
    }

    _tcpError = null;
    final started = await NativeBridge.instance.invoke<bool>(
      'tcp.connectCode',
      {'code': code},
    );
    if (started != true) return false;

    final completer = Completer<bool>();
    void listener() {
      if (_tcpListening && !completer.isCompleted) completer.complete(true);
      if (_tcpError != null && !completer.isCompleted) {
        completer.complete(false);
      }
    }

    addListener(listener);
    try {
      return await completer.future.timeout(timeout, onTimeout: () => false);
    } finally {
      removeListener(listener);
    }
  }

  /// 启动后自动连回上次成功连接的电脑（无记录则什么都不做）。
  Future<void> autoReconnect() async {
    if (bluetoothMode || _tcpListening) return;
    final code =
        await NativeBridge.instance.invoke<String>('tcp.lastCode') ?? '';
    if (code.isEmpty) return;
    final started = await NativeBridge.instance.invoke<bool>(
      'tcp.connectCode',
      {'code': code},
    );
    if (started == true) {
      // 连接结果由 tcp 事件回调更新，这里不阻塞
      debugPrint('tcp: auto reconnect -> $code');
    }
  }

  Future<void> _onCtrl(String raw) async {
    try {
      final obj = jsonDecode(raw);
      if (obj is! Map) return;
      if (obj['cmd'] == 'keymap' && obj['double'] is List) {
        await AppSettings.instance.setDoubleKeys(
          (obj['double'] as List).whereType<String>().toList(),
        );
        if (obj['labels'] is Map) {
          await AppSettings.instance.setKeyLabels(
            Map<String, dynamic>.from(obj['labels'] as Map),
          );
        }
        if (obj['sideKeys'] is Map) {
          await AppSettings.instance.setSideKeys(
            Map<String, dynamic>.from(obj['sideKeys'] as Map),
          );
        }
        return;
      }
      if (obj['cmd'] == 'airmouse' && obj['cfg'] is Map) {
        final c = obj['cfg'] as Map;
        final st = AppSettings.instance;
        final sens = c['sensitivity'];
        final smooth = c['smoothing'];
        final inv = c['invertY'];
        final color = c['arrowColor'];
        final size = c['arrowSize'];
        final win = c['airDpiWin'] ?? c['dpiWin'];
        final mac = c['airDpiMac'] ?? c['dpiMac'];
        if (win is num) await st.setAirDpiWin(win.round());
        if (mac is num) await st.setAirDpiMac(mac.round());
        if (sens is num && win == null && mac == null) {
          await st.setAirSensitivity(sens.toDouble());
        }
        if (smooth is num) await st.setAirSmoothing(smooth.toDouble());
        if (inv is bool) await st.setAirInvertY(inv);
        if (color is num) {
          await st.setAirArrow(
            color.toInt(),
            size is num ? size.toDouble() : st.airArrowSize,
          );
        }
        return;
      }
      // 触控板参数：电脑端和手机端是同一套配置项，连上时以电脑端为准
      if (obj['cmd'] == 'touchpad' && obj['cfg'] is Map) {
        final c = obj['cfg'] as Map;
        final st = AppSettings.instance;
        final sens = c['sensitivity'];
        final ms = c['longPressMs'];
        final act = c['longPressAction'];
        final two = c['twoFingerClick'];
        final three = c['threeFingerClick'];
        final win = c['dpiWin'] ?? c['touchpadDpiWin'];
        final mac = c['dpiMac'] ?? c['touchpadDpiMac'];
        if (win is num) await st.setTouchpadDpiWin(win.round());
        if (mac is num) await st.setTouchpadDpiMac(mac.round());
        if (sens is num && win == null && mac == null) {
          await st.setTouchpadSensitivity(sens.toDouble());
        }
        if (ms is num) await st.setLongPressMs(ms.round());
        if (act is String) await st.setLongPressAction(act);
        if (two is String) await st.setTwoFingerClick(two);
        if (three is String) await st.setThreeFingerClick(three);
        return;
      }
      // 电脑端光标位置回传（15Hz）：飞鼠迷你光标点 + 卡边判定都靠它
      if (obj['cmd'] == 'cursor') {
        CursorLink.instance.onCursor(obj.cast<String, dynamic>());
        return;
      }
      // 时延测量回包：同一个 t 原样回来，差值就是 RTT
      if (obj['cmd'] == 'pong') {
        final t = obj['t'];
        if (t is num) {
          final sentAt = t.toInt();
          final rtt = DateTime.now().millisecondsSinceEpoch - sentAt;
          if (rtt >= 0 && rtt < 2000) {
            final v = opusFrameMs + (rtt / 2).round() + pcDecodeMs;
            if (v != _latencyMs) {
              _latencyMs = v;
              notifyListeners();
            }
            if (_pingSentAt == sentAt) {
              _pingSentAt = null;
              _pingTimeout?.cancel();
              _pingTimeout = null;
              _linkTracker.addRttSample(rtt.toDouble());
              _refreshQuality();
            }
          }
        }
        return;
      }
      // 电脑端全字段 profile：逐字段应用并持久化，然后复位各处余量。
      if (obj['cmd'] == 'profile' && obj['cfg'] is Map) {
        final cfg = Map<String, dynamic>.from(obj['cfg'] as Map);
        await AppSettings.instance.applyRemoteProfile(cfg);
        // DPI 已在 applyRemoteProfile 中按四组独立字段写入；
        // 不能再拿旧的单值 sensitivity 覆盖当前平台。
        HidService.instance.resetPointerRemainder();
        AirMouse.instance.resetFilter();
        CursorLink.instance.reset();
        await syncPlatformMode();
        unawaited(InputModeController.instance.notifyCurrentMode());
        return;
      }
      // 电脑端请求恢复指针（仍受 10 秒冷却约束）。
      if (obj['cmd'] == 'link.resume') {
        InputModeController.instance.resumePointer();
        unawaited(_sendLinkState());
        return;
      }
    } catch (_) {
      // 陌生指令直接忽略
    }
  }

  @override
  void dispose() {
    _pollTimer?.cancel();
    _pollTimer = null;
    _pingTimer?.cancel();
    _pingTimer = null;
    _kaOnTimer?.cancel();
    _kaOnTimer = null;
    _kaOffTimer?.cancel();
    _kaOffTimer = null;
    _pingTimeout?.cancel();
    _pingTimeout = null;
    InputModeController.instance.removeListener(_onInputModeChanged);
    super.dispose();
  }

  void onTcpEvent(Map<String, dynamic> evt) {
    // 电脑端下发的控制指令（目前用：飞鼠参数）
    final ctrl = evt['ctrl'];
    if (ctrl is String && ctrl.isNotEmpty) {
      _ctrlChain = _ctrlChain.then((_) => _onCtrl(ctrl));
      return;
    }
    final state = evt['state'] as String?;
    if (state == null) return;
    if (state == 'listening' || state == 'connected') {
      final wasOff = !_tcpListening;
      _tcpListening = true;
      _tcpAddress = evt['address'] as String?;
      _tcpMode = evt['mode'] as String?;
      _tcpError = null;
      final p = evt['port'];
      if (p is int) _tcpPort = p;
      _scheduleKeepAlive(true);
      notifyListeners();
      // 刚连上就先测一次，底栏别停在「延迟 --」
      if (wasOff) {
        _linkTracker.reset(toGood: true);
        unawaited(_ping());
        unawaited(syncPlatformMode());
        unawaited(InputModeController.instance.notifyCurrentMode());
        _refreshQuality(); // severe → good，让电脑端知道链路已恢复
      }
    } else if (state == 'stopped' ||
        state == 'error' ||
        state == 'disconnected') {
      _tcpListening = false;
      _tcpAddress = null;
      _tcpMode = null;
      final msg = evt['message']?.toString();
      _tcpError = (state == 'error' && msg != null && msg.isNotEmpty)
          ? msg
          : (state == 'error' ? 'TCP 连接出错' : null);
      if (_tcpError != null && _tcpError!.contains('配对码')) {
        // 电脑端每次启动都换 token，旧连接码必须忘掉，避免下次启动又自动重试
        unawaited(NativeBridge.instance.invoke<void>('tcp.forgetCode'));
      }
      _scheduleKeepAlive(false);
      CursorLink.instance.reset();
      _onLinkLost(reason: evt['reason']?.toString() ?? '与电脑的连接已断开');
      notifyListeners();
    }
    // TCP 链路变化会影响输入通道（蓝牙 HID / IP 直连 / USB 网络）
    unawaited(HidService.instance.refreshChannel());
  }
}

class Result {
  final bool ok;
  final String? error;
  Result.ok() : ok = true, error = null;
  Result.fail(this.error) : ok = false;
}

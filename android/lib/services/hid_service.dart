import 'dart:async';

import 'package:flutter/foundation.dart';

import '../services/app_settings.dart';
import '../services/link_quality.dart';
import '../services/native_bridge.dart';
import '../services/weak_net.dart';

/// 触控板与宏键：经典蓝牙 HID（免驱）。
class HidService extends ChangeNotifier {
  HidService._() {
    _sub = NativeBridge.instance.events.listen(_onEvent);
  }

  static final HidService instance = HidService._();

  StreamSubscription<Map<String, dynamic>>? _sub;
  bool _enabled = true;      // 用户开关（默认开）
  /// 只有 TransportService 明确切到蓝牙模式后才为 true：非蓝牙模式下
  /// 绝不调用原生注册 HID，避免启动蓝牙进程/广播。
  bool _bluetoothMode = false;
  bool _registered = false;
  bool _hostConnected = false;
  String _message = '未启用蓝牙模式';
  String _channel = 'none';  // bt / tcp / none

  // 触控板亚像素余量：慢速移动时不足 1px 的增量累积到下次一起发
  double _resX = 0;
  double _resY = 0;
  double _scrollResX = 0;
  double _scrollResY = 0;

  // 输出合并：指针/滚轮增量先累积，固定 8ms（约 125Hz）发一次。
  // 高频原始事件若逐条下发，蓝牙 HID 报告周期（11.25ms）与传输层队列
  // 会产生「攒一批再吐一批」的段落感；合并后位移总量守恒，步进均匀线性。
  double _wheelPx = 0;
  double _wheelPy = 0;
  Timer? _flushTimer;
  bool _flushing = false;
  final List<Completer<void>> _moveWaiters = <Completer<void>>[];
  // 输出合并节拍：弱网下拉长到 24ms，把多次增量合并成更少的包（位移守恒），
  // 降低单位时间包数即降低丢包概率；good 档维持 8ms 手感不变。
  Duration _flushInterval =
      const Duration(milliseconds: WeakNetPacing.goodFlushMs);
  static const double _scrollPxPerNotch = 40.0;

  /// 链路质量变化时调整合并节拍。只影响“何时发”，不改增量累计逻辑，
  /// 因此无论强弱网，位移总量都守恒。
  void applyLinkQuality(LinkQuality quality) {
    final ms = WeakNetPacing.flushIntervalMs(quality);
    final next = Duration(milliseconds: ms);
    if (next == _flushInterval) return;
    _flushInterval = next;
    // 下一拍按新间隔调度；已有 timer 先取消，避免旧节拍残留。
    _flushTimer?.cancel();
    _flushTimer = null;
    if (_hasPending()) _scheduleFlush();
    notifyListeners();
  }

  bool get enabled => _enabled;
  bool get bluetoothMode => _bluetoothMode;
  bool get registered => _registered;
  bool get hostConnected => _hostConnected;
  String get message => _message;
  /// 当前平台模式下触控板的灵敏度倍率（来自 AppSettings 的独立 DPI）
  double get pointerSensitivity => AppSettings.instance.touchpadSensitivity;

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
      case 'ble':
        return '蓝牙 BLE · 触控板与快捷键可用';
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
        _message = event['message']?.toString() ??
            '电脑断开 HID（点击「注册 HID」重试）';
        break;
      case 'error':
        _registered = false;
        _message = event['message']?.toString() ?? 'HID 错误';
        break;
    }
    notifyListeners();
    refreshChannel();
  }

  /// 兼容旧接口 / 电脑端单值下发：只更新当前平台模式的触控板 DPI
  void setSensitivity(double value) {
    unawaited(AppSettings.instance.setTouchpadSensitivity(value));
    notifyListeners();
  }

  /// 由 TransportService 在切到/离开蓝牙模式时调用。
  void setBluetoothMode(bool on) {
    if (_bluetoothMode == on) return;
    _bluetoothMode = on;
    if (!on) {
      _registered = false;
      _hostConnected = false;
      _message = '未启用蓝牙模式';
    }
    notifyListeners();
  }

  /// 用户开关：关掉就自动 unregister，再开自动 register（仅蓝牙模式下生效）。
  Future<void> setEnabled(bool v) async {
    if (_enabled == v) return;
    _enabled = v;
    if (v) {
      if (_bluetoothMode) await register();
    } else {
      await unregister();
    }
    notifyListeners();
  }

  Future<void> register({bool silent = false}) async {
    // 非蓝牙模式硬闸门：即使被其他入口调用，也绝不启动蓝牙 HID。
    if (!_bluetoothMode) {
      _registered = false;
      _hostConnected = false;
      _message = '未启用蓝牙模式';
      notifyListeners();
      return;
    }
    final ok = await NativeBridge.instance.hidRegister(silent: silent);
    _registered = ok;
    _message = ok
        ? 'HID 已注册'
        : 'HID 注册失败（检查蓝牙/配对后重新点击「注册 HID」）';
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
  /// 这里把不足一像素的余量累积下来，并按 8ms 节拍合并发送，位移总量守恒、
  /// 步进均匀；返回的 Future 在下一个节拍真正发出后完成。
  Future<void> move(double dx, double dy) async {
    if (!_enabled) return;
    final sens = AppSettings.instance.touchpadSensitivity;
    _resX += dx * sens;
    _resY += dy * sens;
    _scheduleFlush();
    final completer = Completer<void>();
    _moveWaiters.add(completer);
    return completer.future;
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
    _scrollResX = 0;
    _scrollResY = 0;
    _wheelPx = 0;
    _wheelPy = 0;
  }

  void _scheduleFlush() {
    _flushTimer ??= Timer(_flushInterval, _flushTick);
  }

  bool _hasPending() {
    if (_moveWaiters.isNotEmpty) return true;
    if (_resX.truncate() != 0 || _resY.truncate() != 0) return true;
    if (_wheelPx.abs() >= 1e-6 || _wheelPy.abs() >= 1e-6) return true;
    return false;
  }

  void _flushTick() {
    _flushTimer = null;
    if (_flushing) {
      // 上一次节拍的原生调用还没回来：等它完成后会再调度
      _scheduleFlush();
      return;
    }
    _flushing = true;
    final waiters = List<Completer<void>>.of(_moveWaiters);
    _moveWaiters.clear();
    unawaited(_flushPending().whenComplete(() {
      _flushing = false;
      for (final c in waiters) {
        if (!c.isCompleted) c.complete();
      }
      if (_hasPending()) _scheduleFlush();
    }));
  }

  Future<void> _flushPending() async {
    await _flushMove();
    await _flushWheel();
  }

  Future<void> _flushMove() async {
    if (!_enabled) {
      _resX = 0;
      _resY = 0;
      return;
    }
    var remainX = _resX.truncate();
    var remainY = _resY.truncate();
    if (remainX == 0 && remainY == 0) return;
    _resX -= remainX;
    _resY -= remainY;
    // 蓝牙 HID 单次最大 ±127，拆成多段发送（网络通道同样适用）
    while (remainX != 0 || remainY != 0) {
      final stepX = remainX.clamp(-127, 127);
      final stepY = remainY.clamp(-127, 127);
      await NativeBridge.instance.hidMove(stepX, stepY);
      remainX -= stepX;
      remainY -= stepY;
    }
  }

  /// 双指滚动（像素增量）：累积到节拍后平滑下发。
  /// - TCP / BLE：把像素增量（浮点）交给电脑端做像素级平滑滚动（macOS 用
  ///   kCGScrollEventUnitPixel；Windows 按 40px/档折算滚轮档位）；
  /// - 蓝牙 HID：HID 报告只有整档滚轮，按 40px/档累积余量后发整数档位。
  Future<void> scroll(double dx, double dy) async {
    if (!_enabled) return;
    _wheelPx += dx;
    _wheelPy += dy;
    _scheduleFlush();
  }

  Future<void> _flushWheel() async {
    if (!_enabled) {
      _wheelPx = 0;
      _wheelPy = 0;
      return;
    }
    final dx = _wheelPx;
    final dy = _wheelPy;
    _wheelPx = 0;
    _wheelPy = 0;
    if (dx == 0 && dy == 0) return;
    if (_channel == 'bt') {
      _scrollResX += -dx / _scrollPxPerNotch;
      // 手指上滑（dy<0）→ 负滚轮档位 → 页面上滑（内容跟随手指）
      _scrollResY += dy / _scrollPxPerNotch;
      var nx = _scrollResX.truncate();
      var ny = _scrollResY.truncate();
      _scrollResX -= nx;
      _scrollResY -= ny;
      while (nx != 0) {
        final step = nx.clamp(-10, 10);
        await NativeBridge.instance.hidScroll(step, horizontal: true);
        nx -= step;
      }
      while (ny != 0) {
        final step = ny.clamp(-10, 10);
        await NativeBridge.instance.hidScroll(step);
        ny -= step;
      }
      return;
    }
    // TCP / BLE（或通道尚未刷新）：把像素增量交给原生按当前通道分发，
    // 原生侧优先蓝牙 HID → TCP → BLE，不会因 _channel 暂时为 none 而丢滚动。
    try {
      // 电脑端按像素增量翻译：手指上滑 = 页面上滑，左右滑动同理
      await NativeBridge.instance.hidScrollPixels(px: -dx, py: -dy);
    } catch (_) {}
  }

  // 当前处于按下状态的鼠标键。用来拦掉「没有按下配对的抬起」：
  // 触控板在语音开始/屏幕旋转时会做防御性释放，之前无条件给电脑发
  // right-up，系统/应用把孤立的右键抬起当成右键点击 → 凭空弹出右键菜单。
  final Set<String> _buttonsDown = <String>{};

  /// 当前仍按住的鼠标键（只读）。
  Set<String> get buttonsDown => Set<String>.unmodifiable(_buttonsDown);

  Future<void> button(String name, bool down) async {
    if (!_enabled) return;
    if (down) {
      _buttonsDown.add(name);
    } else {
      // 从未按下（或已经抬起过）的键，直接丢弃这次抬起，不发给电脑。
      if (!_buttonsDown.remove(name)) return;
    }
    await NativeBridge.instance.hidButton(name, down);
  }

  /// 只释放真正按住的键（语音让路、横竖屏切换等中断场景调用）。
  /// 不再盲目发 left/right/middle 三个抬起，避免凭空触发右键菜单。
  Future<void> releaseHeldButtons() async {
    for (final name in _buttonsDown.toList()) {
      await button(name, false);
    }
  }

  /// 一次完整点按（左/右/中键）；连续两次自然构成系统双击。
  Future<void> click(String name) async {
    if (!_enabled) return;
    await button(name, true);
    await Future.delayed(const Duration(milliseconds: 45));
    await button(name, false);
  }

  /// 触控板语义手势；TCP 下交给电脑端按系统翻译，HID 下按 mode 发快捷键。
  Future<bool> gesture(String action, {String mode = 'win'}) async {
    if (!_enabled) return false;
    try {
      return await NativeBridge.instance.inputGesture(action, mode: mode);
    } catch (_) {
      return false;
    }
  }

  Future<bool> macroKey(String macro) async {
    if (!_enabled) return false;
    return NativeBridge.instance.hidMacroKey(macro);
  }

  @override
  void dispose() {
    _flushTimer?.cancel();
    _flushTimer = null;
    for (final c in _moveWaiters) {
      if (!c.isCompleted) c.complete();
    }
    _moveWaiters.clear();
    _sub?.cancel();
    super.dispose();
  }
}

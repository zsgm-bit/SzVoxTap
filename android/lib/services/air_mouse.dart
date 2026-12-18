import 'dart:async';

import 'package:flutter/foundation.dart';
import 'package:sensors_plus/sensors_plus.dart';

import 'air_mouse_filter.dart';
import 'app_settings.dart';
import 'cursor_link.dart';
import 'hid_service.dart';
import 'input_mode.dart';
import 'link_quality.dart';
import 'weak_net.dart';

/// 飞鼠：把手机角速度积分成电脑光标位移。
///
/// 相对上一版的三个关键改动（都是为了解决「慢速精准移动一顿一顿」）：
///
///   1. **输出限频 100Hz**：蓝牙 HID 的 interrupt 通道只有约 11.25ms 一个报告
///      周期。上一版每个陀螺仪采样（200~400Hz）都发一次报告，协议栈排队溢出后
///      变成「攒一批再吐出来」，慢速时每帧才 1px，看起来就是一顿一顿。
///      现在位移先攒在 filter 里，固定 10ms 取一次整数像素发出去。
///   2. **dt 无关的指数平滑**：`alpha` 改成 `1-exp(-dt/tau)`，采样间隔抖动
///      不再改变等效时间常数（上一版按「每采样」算 alpha，dt 一抖输出就忽大忽小）。
///   3. **软死区 + 自适应阈值**：阈值附近用 smoothstep 连续过渡，不再在阈值处
///      0/非 0 脉冲；阈值本身按实测静止噪声自适应。
///
/// 具体数值计算都在 [AirMouseFilter]（纯 Dart，有单测覆盖）。
class AirMouse extends ChangeNotifier {
  AirMouse._() {
    // 输入通道变化（蓝牙 HID ↔ USB/Wi-Fi）会决定光标位置能不能回传：
    // 纯蓝牙 HID 是单向的，拿不到电脑光标坐标。
    HidService.instance.addListener(_syncCursorWatch);
    CursorLink.instance.onReanchor = reanchorEdge;
  }
  static final AirMouse instance = AirMouse._();

  StreamSubscription<GyroscopeEvent>? _sub;
  bool _active = false;
  bool get active => _active;

  /// 指针武装状态（按住触控板操控区 = true）。
  ///
  /// 「按住=移动、松手=锁定」是空中鼠标的成熟模式（Steam Input 的
  /// Hold to Enable Gyro、EvilKey 的 HOLD TO MOVE 都是它）：
  ///   - 只有武装期间才向外发位移——操作起止有明确边界；
  ///   - 未武装期间陀螺仪照常采样、零偏照常学习，但输出直接丢弃，
  ///     手机怎么动都不会累积像素；
  ///   - arm/disarm 各做一次 reanchor，起点不跳变、松手不可能再飘。
  bool _armed = false;
  bool get armed => _armed;

  /// 开始操控：接近静止时以当前姿态为零点；甩腕中按下则不动零偏（交给静止期回收）。
  void arm() {
    if (!_active || _armed) return;
    if (AppSettings.instance.platformMode == 'mac') return;
    _armed = true;
    _filter.reanchorOnArm();
    _lastSend = null;
    _pxWindow = 0;
    _armElapsed = 0;
    notifyListeners();
  }

  /// 停止操控：清残速与余量，**不写零偏**（松手常在动作末尾）。
  void disarm() {
    if (!_armed) return;
    _armed = false;
    _filter.reanchorOnRelease();
    _lastSend = null;
    _pxWindow = 0;
    _armElapsed = 0;
    notifyListeners();
  }

  /// 陀螺仪是否已判定「用户停手」（设置页用来解释光标为什么不再漂）
  bool get atRest => _active && _filter.atRest;

  // ---------------------------------------------------------------- 诊断
  /// 启动后收到的陀螺仪采样数（0 表示传感器没吐数据）
  int _samples = 0;
  int get samples => _samples;

  /// 最近 1 秒发出的光标像素（粗略反映「有没有真的在动」）
  double _pxPerSec = 0;
  double get pxPerSec => _pxPerSec;

  /// 传感器错误信息（null 表示正常）
  String? _lastError;
  String? get lastError => _lastError;

  /// 一句话状态，直接显示在设置页
  String get statusText {
    if (!_active) return '未开启';
    if (_lastError != null) return _lastError!;
    if (_samples == 0) return '等待陀螺仪数据…';
    final rest = _filter.atRest ? ' · 已停手（零偏已归零）' : '';
    return '运行中 · 采样 $_samples · ${_pxPerSec.toStringAsFixed(0)} px/s$rest';
  }

  Timer? _watchdog;
  double _pxWindow = 0;
  Timer? _rateTimer;

  /// HID 报告节流：good 10ms ≈ 100Hz；弱网拉长到 30ms 合并位移，
  /// 位移在 filter 内持续累积，因此包数变少但总量守恒。
  double _sendIntervalMs = WeakNetPacing.goodAirSendMs.toDouble();

  /// 链路质量变化时调整发送节拍（只影响节流间隔，不改积分/累计逻辑）。
  void applyLinkQuality(LinkQuality quality) {
    _sendIntervalMs = WeakNetPacing.airSendMs(quality).toDouble();
  }

  final AirMouseFilter _filter = AirMouseFilter();

  DateTime? _lastTs;
  Duration? _lastDt;
  DateTime? _lastSend;

  /// 按住后的「静默期」累计时长（秒）。
  ///
  /// 手指按下触控板会带一点机身转动，若立刻积分，用户看到的就是
  /// 「一按下去光标自己先跑一段」。这里在起手 [armSettleMs] 内丢弃位移，
  /// 同时让滤波器继续采样学零偏，过了静默期才允许输出。
  double _armElapsed = 0;
  static const armSettleMs = 150;

  /// 未按住期间，累计多久「幅度安静」后开始逐帧回收零偏（毫秒）。
  static const quietAnchorMs = 1500.0;

  /// UI 统一走控制器做硬互斥；start/stop 仍是底层方法，不反向调控制器。
  void toggle() => InputModeController.instance.toggleAirMouse();

  /// 电脑端 profile 变化后清空滤波器状态（保留传感器订阅与 active）。
  void resetFilter() {
    _filter.reset();
    _lastSend = null;
    _pxWindow = 0;
    _armElapsed = 0;
    notifyListeners();
  }

  /// 重新锚定：把手机当前姿态当成新的零点（等价于把有线鼠标抬起来放回垫子中央）。
  ///
  /// 只解决「位置不顺手」，不会把光标从边缘拉回来——那要用
  /// [CursorLink.recenter]（需要电脑端配合 SetCursorPos）。
  void reanchor() {
    _filter.reanchorManual();
    _pxWindow = 0;
    notifyListeners();
  }

  /// 卡边自动重锚：可能发生在运动中，走限幅低通而不是直写零点。
  void reanchorEdge() {
    _filter.reanchorOnEdge();
    _pxWindow = 0;
    notifyListeners();
  }

  /// 光标位置回传只在 TCP（USB / Wi-Fi）链路上可用；蓝牙 HID 时主动关掉。
  void _syncCursorWatch() {
    final link = CursorLink.instance;
    if (_active && HidService.instance.channel == 'tcp') {
      unawaited(link.startWatch());
    } else {
      unawaited(link.stopWatch());
    }
  }

  void start() {
    if (_active) return;
    // MAC 模式不启用飞鼠，避免全屏触控板被误切到体感操控。
    if (AppSettings.instance.platformMode == 'mac') return;
    _active = true;
    _samples = 0;
    _pxPerSec = 0;
    _pxWindow = 0;
    _lastError = null;
    _resetMotion();
    notifyListeners();
    _syncCursorWatch();
    try {
      // 20ms（50Hz）：光标够顺滑，且低于 Android 12+ 的 200Hz 高采样率门槛
      // （超过 200Hz 需要 HIGH_SAMPLING_RATE_SENSORS 权限，否则静默无数据）
      _sub = gyroscopeEventStream(
        samplingPeriod: SensorInterval.gameInterval,
      ).listen(
        _onGyro,
        onError: (Object e) {
          _lastError = '陀螺仪不可用：$e';
          _active = false;
          notifyListeners();
        },
        cancelOnError: false,
      );
    } catch (e) {
      _active = false;
      _lastError = '陀螺仪不可用：$e';
      notifyListeners();
      return;
    }
    // 1.5s 内一个采样都没收到 → 传感器被系统限制或设备无陀螺仪
    _watchdog = Timer(const Duration(milliseconds: 1500), () {
      if (!_active || _samples > 0) return;
      _lastError = '陀螺仪无数据（设备无陀螺仪，或被系统限制采样）';
      notifyListeners();
    });
    // 每秒刷新一次速率显示
    _rateTimer = Timer.periodic(const Duration(seconds: 1), (_) {
      _pxPerSec = _pxWindow;
      _pxWindow = 0;
      notifyListeners();
    });
  }

  void stop() {
    _watchdog?.cancel();
    _watchdog = null;
    _rateTimer?.cancel();
    _rateTimer = null;
    _sub?.cancel();
    _sub = null;
    if (!_active) {
      notifyListeners();
      return;
    }
    _active = false;
    _resetMotion();
    _syncCursorWatch();
    notifyListeners();
  }

  void _resetMotion() {
    _lastTs = null;
    _lastDt = null;
    _lastSend = null;
    _armed = false;
    _armElapsed = 0;
    _filter.reset();
  }

  void _onGyro(GyroscopeEvent e) {
    if (!_active) return;
    if (AppSettings.instance.platformMode == 'mac') return;
    _samples++;
    final now = e.timestamp;
    final last = _lastTs;
    _lastTs = now;

    // dt：用传感器时间戳。时间戳异常（重复/回退/超长）不再丢帧——
    // 丢帧会让慢速移动直接少一段位移，表现为「走一下停一下」。
    var dt = last == null
        ? 0.005
        : now.difference(last).inMicroseconds / 1e6;
    if (dt <= 0) {
      dt = (_lastDt ?? const Duration(milliseconds: 5)).inMicroseconds / 1e6;
    }
    if (dt > 0.05) dt = 0.05;
    _lastDt = Duration(microseconds: (dt * 1e6).round());

    final s = AppSettings.instance;
    // A 方案：yaw 只看 z，pitch 只看 x，y 轴完全不参与（见 mapAxes）。
    final axes = AirMouseFilter.mapAxes(
      e.x,
      e.y,
      e.z,
      invertY: s.airInvertY,
    );
    final rawH = axes.h;
    final rawV = axes.v;

    _filter.add(
      rawH,
      rawV,
      dt,
      sensitivity: s.airSensitivity,
      smoothing: s.airSmoothing,
    );

    // 未按住（手指没在操控区）：只学零偏不发位移。
    // 静止达标后**逐帧**回收零偏（限幅、拉向均值），所以回收节奏是每帧一步，
    // 不是每 3 秒一步；温漂兜底走同一条路径，不需要额外的定时强制锚定。
    if (!_armed) {
      if (_filter.quietMs >= quietAnchorMs) _filter.settleAnchor();
      return;
    }

    // 起手静默期：按下瞬间的机身抖动不算操控，位移直接丢弃。
    _armElapsed += dt;
    if (_armElapsed * 1000.0 < armSettleMs) {
      _filter.take();       // 丢掉静默期内攒下的像素
      return;
    }

    if (!InputModeController.instance.canSendPointer(
        source: InputMode.airmouse)) {
      // 弱网/断链暂停期间只学零偏，攒下的像素直接丢弃，恢复时不补发。
      _filter.take();
      return;
    }

    final lastSend = _lastSend;
    if (lastSend != null &&
        now.difference(lastSend).inMicroseconds / 1000.0 < _sendIntervalMs) {
      return;
    }
    final (ix, iy) = _filter.take();
    if (ix == 0 && iy == 0) return;
    _lastSend = now;
    _pxWindow += (ix.abs() + iy.abs()).toDouble();
    // 登记发出去的位移：电脑端回传坐标没跟着变就说明顶到屏幕边缘了
    CursorLink.instance.noteSent(ix, iy);
    unawaited(HidService.instance.moveRaw(ix, iy));
  }

  @override
  void dispose() {
    stop();
    super.dispose();
  }
}

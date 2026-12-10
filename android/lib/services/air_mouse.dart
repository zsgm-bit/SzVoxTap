import 'dart:async';

import 'package:flutter/foundation.dart';
import 'package:sensors_plus/sensors_plus.dart';

import 'air_mouse_filter.dart';
import 'app_settings.dart';
import 'hid_service.dart';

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
  AirMouse._();
  static final AirMouse instance = AirMouse._();

  StreamSubscription<GyroscopeEvent>? _sub;
  bool _active = false;
  bool get active => _active;

  /// HID 报告节流：10ms ≈ 100Hz，略高于蓝牙 HID 的 11.25ms 通道周期
  static const _sendIntervalMs = 10.0;

  final AirMouseFilter _filter = AirMouseFilter();

  DateTime? _lastTs;
  Duration? _lastDt;
  DateTime? _lastSend;

  void toggle() => _active ? stop() : start();

  void start() {
    if (_active) return;
    _active = true;
    _resetMotion();
    notifyListeners();
    try {
      _sub = gyroscopeEventStream(
        samplingPeriod: SensorInterval.fastestInterval,
      ).listen(_onGyro, onError: (_) {});
    } catch (_) {
      _active = false;
      notifyListeners();
    }
  }

  void stop() {
    _sub?.cancel();
    _sub = null;
    if (!_active) return;
    _active = false;
    _resetMotion();
    notifyListeners();
  }

  void _resetMotion() {
    _lastTs = null;
    _lastDt = null;
    _lastSend = null;
    _filter.reset();
  }

  void _onGyro(GyroscopeEvent e) {
    if (!_active) return;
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
    // yaw 由 z+y 合成，pitch 由 x 合成；invertY 只翻转上下
    final rawH = -(e.z + e.y);
    final rawV = (s.airInvertY ? 1.0 : -1.0) * e.x;

    _filter.add(
      rawH,
      rawV,
      dt,
      sensitivity: s.airSensitivity,
      smoothing: s.airSmoothing,
    );

    // 输出限频：攒够 10ms 再发一包，匹配 HID 报告周期
    final lastSend = _lastSend;
    if (lastSend != null &&
        now.difference(lastSend).inMicroseconds / 1000.0 < _sendIntervalMs) {
      return;
    }
    final (ix, iy) = _filter.take();
    if (ix == 0 && iy == 0) return;
    _lastSend = now;
    unawaited(HidService.instance.moveRaw(ix, iy));
  }

  @override
  void dispose() {
    stop();
    super.dispose();
  }
}

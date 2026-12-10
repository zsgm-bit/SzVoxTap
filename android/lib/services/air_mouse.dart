import 'dart:async';
import 'dart:math' as math;

import 'package:flutter/foundation.dart';
import 'package:sensors_plus/sensors_plus.dart';

import 'app_settings.dart';
import 'hid_service.dart';

/// 飞鼠：把手机角速度积分成电脑光标位移。
///
/// 算法重构自 GitHub `Siddz-17/AirMouse`（v3.1）公开发布的 ballistics 实现，
/// 关键改动是把原来的「角速度 × 0.6 直接截断成像素」换成完整链路：
///
///   1. `SENSOR_DELAY_FASTEST` 高频采样（这里用 SensorInterval.fastestInterval）
///   2. 动态零偏抑制（静止时学习 MEMS 漂移，避免光标自己跑）
///   3. 连续死区（扣除阈值而非硬截断，消除静止手抖）
///   4. 自适应指数平滑（慢速稳、快速跟手，低延迟）
///   5. 弹道曲线（慢速 0.75x 微操，甩腕最高 1.45x）
///   6. 亚像素累积（不足 1px 的位移留到下一帧，慢速也能持续移动）
///
/// 参考实现：https://github.com/Siddz-17/AirMouse
/// 原项目的 `gyroPxPerRad = 2300`、`deadzoneThreshold = 0.012 rad/s`、
/// `alpha = 0.50 + 0.35*min(1, speed/0.5)` 与
/// `accel = 0.75 + 0.70*min(1, (speed/1.5)^1.1)` 均保留。
class AirMouse extends ChangeNotifier {
  AirMouse._();
  static final AirMouse instance = AirMouse._();

  StreamSubscription<GyroscopeEvent>? _sub;
  bool _active = false;
  bool get active => _active;

  /// 1 rad/s 持续 1 秒 ≈ 2300px（默认灵敏度系数 1.0）
  static const _gyroPxPerRad = 2300.0;
  static const _deadzone = 0.012;      // rad/s，MEMS 静止噪声阈值
  static const _biasThreshold = 0.025; // rad/s，低于此值认为静止
  static const _minSpeed = 0.002;      // rad/s，低于此值不发包

  DateTime? _lastTs;
  double _biasH = 0;
  double _biasV = 0;
  double _smoothH = 0;
  double _smoothV = 0;
  double _accX = 0;
  double _accY = 0;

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
    _biasH = _biasV = 0;
    _smoothH = _smoothV = 0;
    _accX = _accY = 0;
  }

  /// 连续死区：v 超过阈值后只扣掉阈值，不会在边界处跳变。
  double _applyDeadzone(double v) {
    if (v.abs() <= _deadzone) return 0;
    return v - v.sign * _deadzone;
  }

  void _onGyro(GyroscopeEvent e) {
    if (!_active) return;
    final now = e.timestamp;
    final last = _lastTs;
    _lastTs = now;
    if (last == null) return;

    // 用传感器时间戳算 dt：不同手机采样率差异很大，不能用固定步长
    var dt = now.difference(last).inMicroseconds / 1e6;
    if (dt <= 0 || dt > 0.04) return; // 切后台/首帧异常，丢弃避免跳变
    dt = dt.clamp(0.001, 0.04).toDouble();

    final s = AppSettings.instance;
    // 与参考实现一致：yaw 由 z+y 合成，pitch 由 x 合成；invertY 只翻转上下
    final rawH = -(e.z + e.y);
    final rawV = (s.airInvertY ? 1.0 : -1.0) * e.x;

    // 动态零偏：静止时缓慢学习硬件漂移，运动期间不更新
    if (math.sqrt(rawH * rawH + rawV * rawV) < _biasThreshold) {
      _biasH = 0.96 * _biasH + 0.04 * rawH;
      _biasV = 0.96 * _biasV + 0.04 * rawV;
    }
    final inH = _applyDeadzone(rawH - _biasH);
    final inV = _applyDeadzone(rawV - _biasV);

    final speed = math.sqrt(inH * inH + inV * inV);
    // 平滑权重：设置里 0.55 基准 → 静止 alpha≈0.45，快速甩动≈0.80
    final base = 1.0 - s.airSmoothing.clamp(0.0, 0.9);
    final alpha = (base + 0.35 * math.min(1.0, speed / 0.5))
        .clamp(0.25, 0.90)
        .toDouble();
    _smoothH += alpha * (inH - _smoothH);
    _smoothV += alpha * (inV - _smoothV);

    final smoothSpeed = math.sqrt(_smoothH * _smoothH + _smoothV * _smoothV);
    if (smoothSpeed < _minSpeed) return;

    // 弹道曲线：慢速微操更精细，快速甩腕加速（上限 1.45x 防止飞出屏幕）
    final t = math.min(1.0, smoothSpeed / 1.5);
    final accel = math
        .min(1.45, math.max(0.70, 0.75 + 0.70 * math.pow(t, 1.1)))
        .toDouble();
    // 设置页沿用 1.0~6.0，2.6 对应参考实现的 1.0x
    final gain = _gyroPxPerRad * (s.airSensitivity / 2.6) * accel;
    final dx = _smoothH * dt * gain;
    final dy = _smoothV * dt * gain;

    // 亚像素累积：不足 1px 留到下一帧，否则慢速移动永远被 truncate 成 0
    _accX += dx;
    _accY += dy;
    final ix = _accX.truncate();
    final iy = _accY.truncate();
    if (ix == 0 && iy == 0) return;
    _accX -= ix;
    _accY -= iy;
    unawaited(HidService.instance.moveRaw(ix, iy));
  }

  @override
  void dispose() {
    stop();
    super.dispose();
  }
}

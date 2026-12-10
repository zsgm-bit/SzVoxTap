import 'dart:math' as math;

/// 飞鼠的核心滤波链路（纯 Dart，不依赖 Flutter，方便单测）。
///
/// 处理顺序：动态零偏 → 自适应软死区 → dt 无关的指数平滑 → 弹道增益 →
/// 亚像素累积。外部按固定节拍调用 [take] 取走整数像素，从而把「传感器采样率」
/// 和「HID 报告率」解耦。
class AirMouseFilter {
  AirMouseFilter({this.gyroPxPerRad = 2300.0});

  /// 1 rad/s 持续 1 秒对应的像素数
  final double gyroPxPerRad;

  static const minDeadzone = 0.0035;
  static const maxDeadzone = 0.018;
  static const stillThreshold = 0.030;

  double biasH = 0;
  double biasV = 0;
  double noiseH = 0.006;
  double noiseV = 0.006;
  double smoothH = 0;
  double smoothV = 0;
  double pendX = 0;
  double pendY = 0;
  int warmup = 0;

  void reset() {
    biasH = 0;
    biasV = 0;
    noiseH = 0.006;
    noiseV = 0.006;
    smoothH = 0;
    smoothV = 0;
    pendX = 0;
    pendY = 0;
    warmup = 0;
  }

  /// 软死区：阈值内归零，阈值外经 smoothstep 过渡到「扣掉阈值」的线性区。
  /// 硬截断会在阈值附近产生 0 / 非 0 的脉冲，慢速精准移动时表现为一顿一顿。
  static double gate(double v, double dz) {
    final a = v.abs();
    if (a <= dz) return 0;
    final t = ((a - dz) / (dz * 1.2)).clamp(0.0, 1.0);
    final s = t * t * (3 - 2 * t);
    return v.sign * (a - dz) * s;
  }

  /// 输入一帧角速度（rad/s，水平/垂直，符号已按用户偏好翻转）与采样间隔（秒），
  /// 位移累积到 [pendX]/[pendY]。
  void add(
    double rawH,
    double rawV,
    double dt, {
    required double sensitivity,
    required double smoothing,
  }) {
    // ---- 动态零偏 + 噪声估计（只在静止时学习） ----
    final devH = rawH - biasH;
    final devV = rawV - biasV;
    final still = (devH * devH + devV * devV) < stillThreshold * stillThreshold;
    if (still) {
      final k = warmup < 20 ? 0.25 : 0.02;
      biasH += k * devH;
      biasV += k * devV;
      noiseH += 0.05 * (devH.abs() - noiseH);
      noiseV += 0.05 * (devV.abs() - noiseV);
      warmup++;
    }

    final dzH = (noiseH * 2.2).clamp(minDeadzone, maxDeadzone).toDouble();
    final dzV = (noiseV * 2.2).clamp(minDeadzone, maxDeadzone).toDouble();
    final inH = gate(rawH - biasH, dzH);
    final inV = gate(rawV - biasV, dzV);

    // ---- dt 无关的指数平滑：慢速时间常数大（稳），快速小（跟手） ----
    final speed = math.sqrt(inH * inH + inV * inV);
    final fast = (speed / 0.6).clamp(0.0, 1.0).toDouble();
    final tauMs = (6.0 + 16.0 * smoothing) * (1.15 - 0.45 * fast);
    final alpha = 1 - math.exp(-dt / (tauMs / 1000.0));
    smoothH += alpha * (inH - smoothH);
    smoothV += alpha * (inV - smoothV);

    final smoothSpeed = math.sqrt(smoothH * smoothH + smoothV * smoothV);

    // ---- 弹道曲线：慢速 0.85x 微操，快速甩腕最高 1.5x ----
    final t = (smoothSpeed / 1.5).clamp(0.0, 1.0).toDouble();
    final accel =
        math.min(1.5, math.max(0.85, 0.85 + 0.65 * math.pow(t, 1.1)));
    final gain = gyroPxPerRad * (sensitivity / 2.6) * accel;

    // 亚像素累积：不足 1px 留到下一帧，慢速也能持续移动
    pendX += smoothH * dt * gain;
    pendY += smoothV * dt * gain;
  }

  /// 取走整数像素（余量留在 pending 里），没有整数位移时返回 (0,0)。
  (int, int) take() {
    final ix = pendX.truncate();
    final iy = pendY.truncate();
    if (ix != 0 || iy != 0) {
      pendX -= ix;
      pendY -= iy;
    }
    return (ix, iy);
  }
}

import 'dart:math' as math;

/// 屏幕归一化 + 速度相关加速曲线。
///
/// 取代旧的「固定 DPI」：小屏飘、大屏卡、慢速不精细、快速跨屏难的根源是
/// 把手机上的位移直接乘一个常数。这里改成：
///
///   1) 屏幕对角线归一化：手指在手机屏滑过的比例 → 电脑屏上的位移比例；
///   2) 自适应加速曲线 g(v)：低速 0.3x 精细、中速 1:1、高速 3.5x 跨屏；
///   3) 相对增益 g_user：只暴露 ±20%~30%，不暴露绝对 DPI；
///   4) 拖拽锁：进入拖拽时冻结映射参数，释放后再恢复动态计算，
///      禁止拖拽中参数切换导致光标跳变。
///
/// 纯 Dart、无 Flutter 依赖，便于单测。
class PointerMapping {
  const PointerMapping({
    this.displayDiagonal = 2203.0,   // 基准电脑屏对角线（1920x1080 逻辑像素）
    this.rawDiagonal = 1080.0,       // 手机屏对角线（逻辑像素，运行时注入）
    this.userGain = 1.0,             // 0.8~1.2
    this.refSpeed = 1.5,             // 速度归一化参考（rad/s 或等价量）
    this.minGain = 0.3,
    this.maxGain = 3.5,
    this.curveExponent = 2.2,
  });

  /// 电脑光标所在显示器的逻辑对角线（px）。多屏时动态切换。
  final double displayDiagonal;

  /// 手机屏幕对角线（逻辑像素）。
  final double rawDiagonal;

  /// 用户相对增益，限制在 [0.8, 1.2]。
  final double userGain;

  /// 速度归一化参考值。
  final double refSpeed;

  final double minGain;
  final double maxGain;
  final double curveExponent;

  /// 归一化因子 k = displayDiagonal / rawDiagonal。
  /// 取不到物理尺寸/DPI 时退化为逻辑分辨率对角线，Tooltip 据此说明基准来源。
  double get k => displayDiagonal / (rawDiagonal <= 0 ? 1 : rawDiagonal);

  /// 相对增益（夹到 ±20%）。
  double get gUser => userGain.clamp(0.8, 1.2);

  /// 加速曲线 g(v) = min + (max-min) · v^p，v∈[0,1]。
  /// v=0 → min(0.3x)，v≈0.5 → 1.0x（1:1），v=1 → max(3.5x)。
  double curve(double speed) {
    final v = (speed / (refSpeed <= 0 ? 1 : refSpeed)).clamp(0.0, 1.0);
    return minGain + (maxGain - minGain) * math.pow(v, curveExponent);
  }

  /// 触控板：手指滑过比例 → 电脑位移。
  /// [fingerDelta] 为手指在手机屏上的位移（同 rawDiagonal 单位）。
  double touchpadDelta(double fingerDelta) {
    final ratio = fingerDelta / (rawDiagonal <= 0 ? 1 : rawDiagonal);
    return ratio * displayDiagonal * gUser;
  }

  /// 飞鼠：角速度积分的基础增益，叠加归一化、用户增益与加速曲线。
  /// [basePxPerRad] 是原 gyroPxPerRad（按基准屏标定）。
  double airGain(double speed, double basePxPerRad) {
    return basePxPerRad * (displayDiagonal / (displayDiagonal <= 0 ? 1 : 2203.0)) *
        gUser * curve(speed);
  }

  /// 基准来源说明（供 Tooltip 展示）。
  String get basisDescription =>
      '归一化基准：屏幕逻辑对角线 $displayDiagonal px / 手机 $rawDiagonal px';
}

/// 拖拽锁：进入拖拽时冻结映射参数，释放后恢复动态计算。
class DragMappingLock {
  PointerMapping? _frozen;

  bool get locked => _frozen != null;

  /// 进入拖拽：冻结当前映射。
  void lock(PointerMapping mapping) => _frozen = mapping;

  /// 拖拽期间取映射：始终返回冻结值，忽略传入的新参数。
  PointerMapping resolve(PointerMapping current) => _frozen ?? current;

  /// 释放拖拽：解冻。
  void unlock() => _frozen = null;
}

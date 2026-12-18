import 'dart:math' as math;

import 'pointer_mapping.dart';

/// 飞鼠的核心滤波链路（纯 Dart，不依赖 Flutter，方便单测）。
///
/// 参考项目：
/// - AirMouse（cornradio）https://github.com/cornradio/AirMouse ：陀螺仪飞鼠与微小动作滤除
/// - AirMouse（Siddz-17）https://github.com/Siddz-17/AirMouse ：动态零偏、连续死区、自适应平滑、弹道曲线与亚像素累积
/// - VibePad https://github.com/ignatovv/VibePad ：摇杆死区与迟滞、按 press/release 触发的交互设计
/// - MoteDeck https://github.com/HZDavy/MoteDeck ：按键语义映射与多注入后端的产品参考
///
/// 处理顺序：静止判定 → 动态零偏 → 自适应软死区 → dt 无关的指数平滑 →
/// 弹道增益 → 亚像素累积。外部按固定节拍调用 [take] 取走整数像素，从而把
/// 「传感器采样率」和「HID 报告率」解耦。
///
/// 关于「光标自己飘走」：
/// 陀螺仪输出的是角速度（增量），光标位置 = 增量之和。静止时陀螺仍有
/// 0.005~0.02 rad/s 的零偏，直接积分就是持续单向漂移。所以零偏必须实时
/// 估计；但「一有输入就学零偏」会把真实的慢速转动也吃掉，表现是慢速微操
/// 推不动。这里的做法是**先确认静止再学**：
///   - 连续 [stillDwellMs] 毫秒低于 [stillThreshold] 才认「用户停手了」；
///   - 确认后以较大增益把零偏拉向当前读数，并衰减平滑残速；
///   - 长时间静止时清掉亚像素余量，避免静止状态每隔几秒「跳 1px」。
class AirMouseFilter {
  AirMouseFilter({this.gyroPxPerRad = 2300.0, PointerMapping? mapping})
      : mapping = mapping ??
            const PointerMapping(displayDiagonal: 2203, rawDiagonal: 1080);

  /// 1 rad/s 持续 1 秒对应的像素数
  final double gyroPxPerRad;

  /// 屏幕归一化 + 加速曲线（替换旧的固定弹道增益）。
  PointerMapping mapping;

  /// 拖拽锁：拖拽期间冻结映射参数，释放后恢复动态计算。
  final DragMappingLock dragLock = DragMappingLock();

  static const minDeadzone = 0.0035;
  static const maxDeadzone = 0.018;

  /// 静止判定阈值（rad/s）。0.015 rad/s ≈ 0.86°/s：
  /// 低于这个角速度人基本感觉不到，当停手处理才能把慢漂吃掉。
  static const stillThreshold = 0.015;

  /// 方差判稳：均值低于此值且方差极小，也算「停手」。
  /// 用来吃掉比 [stillThreshold] 大、但绝对恒定的零偏（手机陀螺常见 1°/s 级）。
  /// 上限取 0.030 rad/s ≈ 1.7°/s——再快就是人真的在转手腕了。
  static const steadyMean = 0.030;

  /// 判稳的角速度标准差上限（rad/s）。手腕有生理性抖动，真实转动方差远大于此值。
  static const steadyStd = 0.015;

  /// 连续静止多久才认「停手」（毫秒）。太短会把慢速微操误判成静止。
  static const stillDwellMs = 300.0;

  /// 仅由「幅度安静」分支累计的毫秒数。
  ///
  /// [atRest] 不能当「手停了」用：`steady` 分支（均值 <0.030 且方差极小）
  /// 会把 0.02 rad/s 的**匀速慢转**也判成静止，拿它做自动锚定条件会把真实
  /// 动作吸进零偏。`quietMs` 只在 `quiet`（幅度 < [stillThreshold]）时累加，
  /// 匀速慢转走不到这里，所以它是「自动锚定」唯一可用的静止信号。
  double quietMs = 0;

  /// 零偏回收步长与限幅（rad/s）。
  static const settleK = 0.15;
  static const settleMaxStep = 0.004;
  static const biasLimit = 0.05;

  /// 静止超过这个时长就清亚像素余量（毫秒）
  static const settleMs = 700.0;

  double biasH = 0;
  double biasV = 0;
  double noiseH = 0.006;
  double noiseV = 0.006;
  double smoothH = 0;
  double smoothV = 0;
  double pendX = 0;
  double pendY = 0;
  int warmup = 0;

  // 均值/方差估计（时间常数 ~150ms），用于判稳
  double _meanH = 0;
  double _meanV = 0;
  double _sqH = 0;
  double _sqV = 0;

  /// 已连续静止的毫秒数
  double stillMs = 0;

  /// 最近一帧原始角速度（[reanchor] 用它当新零点）
  double lastRawH = 0;
  double lastRawV = 0;

  /// 是否已确认静止（设置页可据此显示「已停手」）
  bool get atRest => stillMs >= stillDwellMs;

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
    stillMs = 0;
    quietMs = 0;
    lastRawH = 0;
    lastRawV = 0;
    _meanH = 0;
    _meanV = 0;
    _sqH = 0;
    _sqV = 0;
  }

  /// 重新锚定：**用户显式操作**（设置页「重定位」）。
  ///
  /// 允许直写 `lastRaw`——语义就是「把手机当前姿态当成新零点」，等价于把有线
  /// 鼠标抬起来放回垫子中央。自动路径不要用这个函数。
  void reanchorManual() {
    smoothH = 0;
    smoothV = 0;
    pendX = 0;
    pendY = 0;
    stillMs = 0;
    quietMs = 0;
    _anchorTo(lastRawH, lastRawV, clampBias: false);
  }

  /// 按下瞬间的锚定。
  ///
  /// **按住期间不做零偏回收**（`settleAnchor` 只在未按住时跑），所以这里的判据
  /// 必须保守：一旦把「甩腕中途的 100ms 低幅窗口」当成静止写进 bias，这个误写
  /// 会污染整次操控，直到松手后才可能被回收。因此默认要求 `quietMs >= 300ms`
  /// （与 [stillDwellMs] 对齐，且用的是幅度分支的 quietMs，不是 atRest）。
  /// 不满足就不写 bias，改由松手后的静止期回收。
  bool reanchorOnArm({double requireQuietMs = stillDwellMs}) {
    smoothH = 0;
    smoothV = 0;
    pendX = 0;
    pendY = 0;
    stillMs = 0;
    final still = quietMs >= requireQuietMs;
    if (still) {
      _anchorTo(lastRawH, lastRawV, clampBias: false);
    } else {
      _resetWindow(lastRawH, lastRawV);
    }
    quietMs = 0;
    return still;
  }

  /// 松手：清残速与余量，**不动零偏**。
  ///
  /// 松手常发生在动作末尾（机身还在转），此刻写 bias 等于把甩腕速度当成零点。
  void reanchorOnRelease() {
    smoothH = 0;
    smoothV = 0;
    pendX = 0;
    pendY = 0;
    stillMs = 0;
    quietMs = 0;
    // 均值窗口必须一起清到当前读数：否则里面还留着甩腕的 0.4 rad/s，
    // 静止判定一满足就把零偏往旧动作拉，表现为松手后光标反向回缩十几像素。
    _resetWindow(lastRawH, lastRawV);
  }

  /// 把 150ms 均值/方差窗口重置到给定读数（不改动零偏）。
  void _resetWindow(double rawH, double rawV) {
    _meanH = rawH;
    _meanV = rawV;
    _sqH = rawH * rawH;
    _sqV = rawV * rawV;
  }

  /// 卡边自动重锚：可能发生在运动中，所以走限幅低通而不是直写。
  ///
  /// 系数 0.2 / 单步 ≤0.006：0.5 时约 10 帧就追上 `lastRaw`，基本等于直写，
  /// 手持续同方向推会让 bias 追着手速走、卡边解除后反向跳。降系数后它只在
  /// 手慢下来时才吸收，限幅负责挡单帧尖峰而不是挡持续跟踪。
  void reanchorOnEdge() {
    smoothH = 0;
    smoothV = 0;
    pendX = 0;
    pendY = 0;
    stillMs = 0;
    quietMs = 0;
    biasH = _clampBias(biasH + _stepToward(lastRawH - biasH, 0.2, 0.006));
    biasV = _clampBias(biasV + _stepToward(lastRawV - biasV, 0.2, 0.006));
    _resetWindow(lastRawH, lastRawV);
  }

  /// 静止期逐帧回收零偏（自动路径唯一入口）。
  ///
  /// 拉向窗口均值而不是单帧读数；单次步长 [settleMaxStep]，总幅值 [biasLimit]。
  /// 返回是否已经收敛到可以停手的程度。
  bool settleAnchor() {
    biasH = _clampBias(
        biasH + _stepToward(_meanH - biasH, settleK, settleMaxStep));
    biasV = _clampBias(
        biasV + _stepToward(_meanV - biasV, settleK, settleMaxStep));
    return (_meanH - biasH).abs() < 0.002 && (_meanV - biasV).abs() < 0.002;
  }

  void _anchorTo(double rawH, double rawV, {required bool clampBias}) {
    biasH = clampBias ? _clampBias(rawH) : rawH;
    biasV = clampBias ? _clampBias(rawV) : rawV;
    // 均值/方差也一起归到新零点，否则 150ms 的旧均值窗口会把零偏又拉回去
    _meanH = rawH;
    _meanV = rawV;
    _sqH = rawH * rawH;
    _sqV = rawV * rawV;
    warmup = 20; // 锚定值可信，后续用正常增益微调
  }

  static double _stepToward(double delta, double k, double maxStep) =>
      delta.abs() < maxStep / k ? k * delta : delta.sign * maxStep;

  static double _clampBias(double v) => v.clamp(-biasLimit, biasLimit);

  /// 兼容旧调用点：等价于用户显式重定位。
  void reanchor() => reanchorManual();

  /// 软死区：阈值内归零，阈值外经 smoothstep 过渡到「扣掉阈值」的线性区。
  /// 硬截断会在阈值附近产生 0 / 非 0 的脉冲，慢速精准移动时表现为一顿一顿。
  static double gate(double v, double dz) {
    final a = v.abs();
    if (a <= dz) return 0;
    final t = ((a - dz) / (dz * 1.2)).clamp(0.0, 1.0);
    final s = t * t * (3 - 2 * t);
    return v.sign * (a - dz) * s;
  }

  /// 飞鼠 A 方案轴映射（纯函数，供测试直接调用）。
  ///
  /// 水平只用 z（左右转身），垂直只用 x（上下俯仰），**完全忽略 y**。
  /// y 轴在常见握持姿态下混着 roll，转 y 会让「水平转动」串到垂直方向。
  /// [invertY] 只翻转垂直方向，不影响水平。
  static ({double h, double v}) mapAxes(
    double x,
    double y,
    double z, {
    bool invertY = false,
  }) {
    // y 显式接收但不参与计算，表达「物理存在、逻辑丢弃」。
    return (h: -z, v: (invertY ? 1.0 : -1.0) * x);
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
    lastRawH = rawH;
    lastRawV = rawV;

    // ---- 均值/方差（时间常数 150ms）----
    final a = 1 - math.exp(-dt / 0.15);
    _meanH += a * (rawH - _meanH);
    _meanV += a * (rawV - _meanV);
    _sqH += a * (rawH * rawH - _sqH);
    _sqV += a * (rawV * rawV - _sqV);
    final meanMag = math.sqrt(_meanH * _meanH + _meanV * _meanV);
    final varH = math.max(0.0, _sqH - _meanH * _meanH);
    final varV = math.max(0.0, _sqV - _meanV * _meanV);
    final std = math.sqrt(varH + varV);

    // ---- 静止判定：绝对安静 或 「恒定但偏大」的零偏 ----
    final devH = rawH - biasH;
    final devV = rawV - biasV;
    final devMag = math.sqrt(devH * devH + devV * devV);
    final quiet = devMag < stillThreshold;
    // 手腕不可能 300ms 保持完全恒定的角速度，方差极小说明这是零偏而不是真动作
    final steady = meanMag < steadyMean && std < steadyStd;

    if (quiet || steady) {
      stillMs += dt * 1000.0;
      // quietMs 只认幅度安静：匀速慢转会满足 steady，但它不是「手停了」
      quietMs = quiet ? quietMs + dt * 1000.0 : 0.0;
      // 噪声估计只在「疑似静止」时更新：运动中的 |dev| 含真实转动，
      // 拿来估噪声会把死区越推越大，最后慢速完全推不动。
      noiseH += 0.03 * (devH.abs() - noiseH);
      noiseV += 0.03 * (devV.abs() - noiseV);
      noiseH = noiseH.clamp(0.004, 0.010);
      noiseV = noiseV.clamp(0.004, 0.010);

      final meanAgrees =
          (_meanH - rawH).abs() + (_meanV - rawV).abs() < steadyStd;
      if (stillMs >= stillDwellMs && meanMag < steadyMean && meanAgrees) {
        // 确认停手：把零偏拉向窗口均值（比单帧读数稳，不会被一帧噪声带跑）。
        // 追加 `meanMag < steadyMean` 这道闸：`quiet` 判的是 raw-bias，松手瞬间
        // 手停了（dev≈0）但均值窗口里还留着刚才甩腕的 0.4 rad/s，照原条件会立刻
        // 把旧动作学成零偏，表现为松手后光标反向回缩十几像素。
        // 再追加 `meanAgrees`：均值必须已经追上当前读数，才认为这段数据真的平稳。
        final k = warmup < 20 ? 0.35 : 0.12;
        biasH += k * (_meanH - biasH);
        biasV += k * (_meanV - biasV);
        warmup++;
        // 残留速度快速衰减，停手后光标不再自己滑一段
        smoothH *= 0.55;
        smoothV *= 0.55;
        if (stillMs >= settleMs) {
          // 长时间静止：丢掉不足 1px 的余量，避免每隔几秒「跳 1px」
          pendX = 0;
          pendY = 0;
        }
      }
    } else {
      stillMs = 0;
      quietMs = 0;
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

    // ---- 自适应加速曲线（屏幕归一化 + 速度相关）----
    // 拖拽期间用冻结的映射，避免参数切换导致光标跳变。
    final activeMapping = dragLock.resolve(mapping);
    // sensitivity 是速度档位（默认 2.6 = 1.0x，继续保持线性，兼容老用户手感）；
    // 相对增益 ±20% 是额外的精细微调，不覆盖 sensitivity。
    final speedScale = sensitivity / 2.6;
    final gain = activeMapping.airGain(smoothSpeed, gyroPxPerRad) * speedScale;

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

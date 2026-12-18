import 'dart:async';
import 'dart:io' show Platform;
import 'dart:math' as math;
import 'dart:typed_data';

import 'package:flutter/scheduler.dart' show Ticker;
import 'package:material_ui/material_ui.dart';
import 'package:shared_preferences/shared_preferences.dart';

import '../services/air_mouse.dart';
import '../services/app_settings.dart';

// ============================================================================
// szVoxTap 触控轨迹（星光 / 刀光）—— 单文件实现
//
// 接入只需两处：
//   1. touchpad.dart：触控区 Stack 外包一层 TouchTrailOverlay(child: ...)；
//   2. settings_page.dart：手势与指针页「显示轨迹」开关后加 const TrailSettingsTiles()。
// 显隐沿用 AppSettings.showTrail；样式 / 颜色由本文件的 TouchTrailSettings 自行持久化。
// ============================================================================

/// 触控轨迹参数（与 HTML 原型 szvoxap-app.html 的 CFG 对齐）。
abstract final class TrailConfig {
  static const int maxPts = 96; // 环形缓冲点上限
  static const double minDtMs = 12; // 采样最小间隔
  static const double minDist = 1.2; // 采样最小位移 px
  static const double ttlMinMs = 320; // 慢速尾迹寿命
  static const double ttlMaxMs = 560; // 快速尾迹寿命（松手 ≤600ms 完全消失）
  static const double vMin = 0.12; // 速度归一化下限 px/ms
  static const double vMax = 2.4; // 速度归一化上限 px/ms
  static const double wMin = 2.4; // 核心最小线宽 px
  static const double wMax = 6.4; // 核心最大线宽 px
  static const double gap = 11; // 快速滑动插值间距 px
}

/// 触控轨迹的样式与颜色（独立持久化：`ui.trailStyle` / `ui.trailColor`）。
class TouchTrailSettings extends ChangeNotifier {
  TouchTrailSettings._() {
    unawaited(_load());
  }

  static final TouchTrailSettings instance = TouchTrailSettings._();

  static const _kStyle = 'ui.trailStyle';
  static const _kColor = 'ui.trailColor';

  /// 轨迹颜色色板（ARGB, 名称），与原型设置页一致
  static const List<(int, String)> palette = [
    (0xFF7AB0FF, '星蓝'),
    (0xFF3CE09B, '极光绿'),
    (0xFFA78BFA, '星紫'),
    (0xFFFFC46B, '流金'),
    (0xFFFF8FB8, '樱粉'),
    (0xFFE2EEFF, '冰白'),
  ];

  /// 轨迹样式：`star`（星光，默认）/ `blade`（刀光）
  String _style = 'star';
  String get style => _style;

  /// 轨迹主色 ARGB，默认星蓝 #7AB0FF
  int _color = 0xFF7AB0FF;
  int get color => _color;

  Future<void> _load() async {
    try {
      final sp = await SharedPreferences.getInstance();
      final st = sp.getString(_kStyle) == 'blade' ? 'blade' : 'star';
      final c = sp.getInt(_kColor) ?? 0xFF7AB0FF;
      if (st == _style && c == _color) return;
      _style = st;
      _color = c;
      notifyListeners();
    } catch (_) {
      // 读取失败用默认值，不影响功能
    }
  }

  Future<void> setStyle(String v) async {
    final next = v == 'blade' ? 'blade' : 'star';
    if (next == _style) return;
    _style = next;
    notifyListeners();
    try {
      final sp = await SharedPreferences.getInstance();
      await sp.setString(_kStyle, next);
    } catch (_) {}
  }

  Future<void> setColor(int argb) async {
    if (argb == _color) return;
    _color = argb;
    notifyListeners();
    try {
      final sp = await SharedPreferences.getInstance();
      await sp.setInt(_kColor, argb);
    } catch (_) {}
  }
}

class _Pt {
  double x = 0, y = 0, t = 0, v = 0, w = 0, ttl = 0;
  int spark = 0;
  double phase = 0, size = 0;
}

/// 轨迹引擎：采样、时间衰减与带状几何；绘制见 [_TrailPainter]。
///
/// - 仅单指滑动采样，单点按下（未滑动）不绘制任何图形；
/// - 速度（px/ms）归一化映射线宽、亮度、尾迹寿命；
/// - 环形缓冲复用点对象，不产生高频 GC。
class TouchTrailEngine {
  TouchTrailEngine() {
    for (var i = 0; i < TrailConfig.maxPts; i++) {
      _pool.add(_Pt());
    }
    _lite = Platform.numberOfProcessors <= 4;
  }

  final List<_Pt> _pool = <_Pt>[];
  final math.Random _rand = math.Random();
  final Stopwatch _clock = Stopwatch()..start();
  late final bool _lite;

  /// 低端机降级：关闭极亮芯层与星芒，减层绘制。
  bool get lite => _lite;

  int _head = 0;
  int _len = 0;
  bool _active = false;
  double _lastX = 0, _lastY = 0, _lastT = 0, _vS = 0;

  double get nowMs => _clock.elapsedMicroseconds / 1000.0;

  /// 是否还需要继续出帧（按住中 / 还有未衰减完的尾迹）。
  bool get needsFrame => _active || _len > 0;

  _Pt _at(int i) => _pool[(_head + i) % TrailConfig.maxPts];

  void _push(double x, double y, double t, double v, double w, double ttl) {
    final int idx;
    if (_len < TrailConfig.maxPts) {
      idx = (_head + _len) % TrailConfig.maxPts;
      _len++;
    } else {
      idx = _head;
      _head = (_head + 1) % TrailConfig.maxPts;
    }
    _pool[idx]
      ..x = x
      ..y = y
      ..t = t
      ..v = v
      ..w = w
      ..ttl = ttl
      // 星芒挂点：随机相位与大小，决定该点是否闪一颗四角星
      ..spark = _rand.nextDouble() < 0.58 ? 1 : 0
      ..phase = _rand.nextDouble() * 6.2832
      ..size = _rand.nextDouble();
  }

  /// 手指按下：开始一笔新轨迹。
  void down(Offset pos) {
    final now = nowMs;
    _active = true;
    _lastX = pos.dx;
    _lastY = pos.dy;
    _lastT = now;
    _vS = 0;
    _push(pos.dx, pos.dy, now, 0, TrailConfig.wMin, TrailConfig.ttlMinMs);
  }

  /// 手指移动：按时间 / 距离采样，速度驱动亮度、线宽与尾迹长度。
  void move(Offset pos) {
    if (!_active) return;
    final now = nowMs;
    final dx = pos.dx - _lastX;
    final dy = pos.dy - _lastY;
    final dist = math.sqrt(dx * dx + dy * dy);
    final dt = now - _lastT;
    if (dt < TrailConfig.minDtMs && dist < 16) return;
    if (dist < TrailConfig.minDist) return;
    final v = dist / math.max(dt, 1.0); // px/ms
    _vS += (v - _vS) * 0.5;
    if (_vS < 0.015) _vS = 0;
    final s = _speedNorm(_vS);
    final w = TrailConfig.wMin + (TrailConfig.wMax - TrailConfig.wMin) * s;
    final ttl =
        TrailConfig.ttlMinMs +
        (TrailConfig.ttlMaxMs - TrailConfig.ttlMinMs) * s;
    // 大跨度插值：快速滑动时避免折角与跳变
    if (dist > TrailConfig.gap * 1.6) {
      final segs = math.min(5, (dist / TrailConfig.gap).floor());
      for (var k = 1; k <= segs; k++) {
        final f = k / (segs + 1);
        _push(_lastX + dx * f, _lastY + dy * f, _lastT + dt * f, _vS, w, ttl);
      }
    }
    _push(pos.dx, pos.dy, now, _vS, w, ttl);
    _lastX = pos.dx;
    _lastY = pos.dy;
    _lastT = now;
  }

  /// 手指抬起：停止采点，尾迹自然淡出。
  void up() {
    if (!_active) return;
    _active = false;
  }

  /// 指针被系统取消 / 页面失焦：残留点寿命收束到 220ms 内快速淡出。
  void cancel() {
    _active = false;
    final now = nowMs;
    for (var i = 0; i < _len; i++) {
      final p = _at(i);
      final age = now - p.t;
      if (p.ttl > age + 220) p.ttl = age + 220;
    }
  }

  /// 立即清空（关闭「显示轨迹」时调用）。
  void clear() {
    _active = false;
    _head = 0;
    _len = 0;
  }

  void prune(double now) {
    while (_len > 0 && now - _at(0).t >= _at(0).ttl) {
      _head = (_head + 1) % TrailConfig.maxPts;
      _len--;
    }
  }

  static double _clamp01(double v) => v < 0 ? 0 : (v > 1 ? 1 : v);
  static double _speedNorm(double v) =>
      _clamp01((v - TrailConfig.vMin) / (TrailConfig.vMax - TrailConfig.vMin));

  // ------------------------------------------------------------ 每帧带状几何
  final Float32List ax = Float32List(TrailConfig.maxPts);
  final Float32List ay = Float32List(TrailConfig.maxPts);
  final Float32List nx = Float32List(TrailConfig.maxPts);
  final Float32List ny = Float32List(TrailConfig.maxPts);
  final Float32List hw = Float32List(TrailConfig.maxPts);
  final Float32List aa = Float32List(TrailConfig.maxPts);
  final Float32List ph = Float32List(TrailConfig.maxPts);
  final Float32List sz = Float32List(TrailConfig.maxPts);
  final Uint8List sp = Uint8List(TrailConfig.maxPts);

  /// 本帧存活点数（同时填充 ax/ay/nx/ny/hw/aa 等数组）。
  int m = 0;

  int build(double now) {
    m = 0;
    final star = TouchTrailSettings.instance.style != 'blade';
    final ws = star ? 0.9 : 1.0;
    for (var i = 0; i < _len; i++) {
      final p = _at(i);
      final life = 1 - _clamp01((now - p.t) / p.ttl);
      if (life <= 0) continue;
      final a = math.pow(life, 1.35).toDouble() * (0.5 + 0.5 * _speedNorm(p.v));
      if (a <= 0.004) continue;
      ax[m] = p.x;
      ay[m] = p.y;
      hw[m] = math.max(0.6, p.w * (0.3 + 0.7 * life)) * ws * 0.5; // 尾迹收细
      aa[m] = a;
      sp[m] = p.spark;
      ph[m] = p.phase;
      sz[m] = p.size;
      m++;
    }
    if (m < 2) return m;
    // 头部收尖（流星针尖，替代钝口 / 圆点）
    hw[m - 1] *= 0.06;
    if (m > 2) hw[m - 2] *= 0.62;
    if (m > 3) hw[m - 3] *= 0.9;
    // 逐点求法线：相邻两段方向平均 → 斜接处自动倒角；
    // 相邻四边形共用同一条边，BlendMode.plus 下无缝且不叠加出圆点。
    for (var i = 0; i < m; i++) {
      double dx, dy;
      if (i == 0) {
        dx = ax[1] - ax[0];
        dy = ay[1] - ay[0];
      } else if (i == m - 1) {
        dx = ax[i] - ax[i - 1];
        dy = ay[i] - ay[i - 1];
      } else {
        final dax = ax[i] - ax[i - 1], day = ay[i] - ay[i - 1];
        final dbx = ax[i + 1] - ax[i], dby = ay[i + 1] - ay[i];
        final la = math.sqrt(dax * dax + day * day);
        final lb = math.sqrt(dbx * dbx + dby * dby);
        if (la < 1e-4) {
          dx = dbx;
          dy = dby;
        } else if (lb < 1e-4) {
          dx = dax;
          dy = day;
        } else {
          dx = dax / la + dbx / lb;
          dy = day / la + dby / lb;
        }
      }
      final l = math.sqrt(dx * dx + dy * dy);
      if (l < 1e-6) {
        nx[i] = 0;
        ny[i] = 1;
      } else {
        nx[i] = -dy / l;
        ny[i] = dx / l;
      }
    }
    return m;
  }
}

// ============================================================================
// 触控区接入：TouchTrailOverlay
// ============================================================================

/// 触控轨迹层：把原触控区内容作为 [child] 传进来即可。
///
/// - 自带 Listener 采集单指滑动（不拦截、不影响原有手势，多指立即停笔）；
/// - 飞鼠开启（[AirMouse.active]）时不绘制；
/// - 显隐跟随 `AppSettings.showTrail`；样式 / 颜色跟随 [TouchTrailSettings]；
/// - 独立 Ticker 自驱重绘，只在按住中 / 有残留尾迹时出帧，不触发外层 setState。
class TouchTrailOverlay extends StatefulWidget {
  const TouchTrailOverlay({super.key, required this.child});

  final Widget child;

  @override
  State<TouchTrailOverlay> createState() => _TouchTrailOverlayState();
}

class _TouchTrailOverlayState extends State<TouchTrailOverlay>
    with SingleTickerProviderStateMixin {
  final TouchTrailEngine _engine = TouchTrailEngine();
  final ValueNotifier<int> _frame = ValueNotifier<int>(0);
  final Set<int> _pointers = <int>{};
  late final Ticker _ticker;
  bool _reduced = false;

  @override
  void initState() {
    super.initState();
    _ticker = createTicker(_onTick);
    AppSettings.instance.addListener(_onShowChanged);
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    _reduced = MediaQuery.of(context).disableAnimations;
  }

  @override
  void dispose() {
    AppSettings.instance.removeListener(_onShowChanged);
    _ticker.dispose();
    _frame.dispose();
    super.dispose();
  }

  void _onShowChanged() {
    if (!AppSettings.instance.showTrail) {
      _engine.clear();
      _ticker.stop();
      _frame.value++;
    }
  }

  void _syncTicker() {
    if (_engine.needsFrame) {
      if (!_ticker.isActive) _ticker.start();
    } else {
      if (_ticker.isActive) _ticker.stop();
      _frame.value++;
    }
  }

  void _onTick(Duration _) {
    _frame.value++;
    if (!_engine.needsFrame && _ticker.isActive) {
      _ticker.stop();
      _frame.value++;
    }
  }

  // ---- 指针：只跟踪单指 ----
  void _onDown(PointerDownEvent e) {
    _pointers.add(e.pointer);
    if (AirMouse.instance.active || !AppSettings.instance.showTrail) {
      _engine.up();
      return;
    }
    if (_pointers.length == 1) {
      _engine.down(e.localPosition);
      _syncTicker();
    } else {
      // 多指落下 → 立即停笔
      _engine.up();
    }
  }

  void _onMove(PointerMoveEvent e) {
    if (!_pointers.contains(e.pointer)) return;
    if (AirMouse.instance.active) {
      _engine.up();
      return;
    }
    if (_pointers.length == 1) {
      _engine.move(e.localPosition);
    } else {
      _engine.up();
    }
  }

  void _onUp(PointerUpEvent e) {
    _pointers.remove(e.pointer);
    _engine.up();
  }

  void _onCancel(PointerCancelEvent e) {
    _pointers.remove(e.pointer);
    _engine.cancel();
  }

  @override
  Widget build(BuildContext context) {
    return Listener(
      behavior: HitTestBehavior.translucent,
      onPointerDown: _onDown,
      onPointerMove: _onMove,
      onPointerUp: _onUp,
      onPointerCancel: _onCancel,
      child: Stack(
        children: [
          widget.child,
          Positioned.fill(
            child: IgnorePointer(
              child: CustomPaint(
                painter: _TrailPainter(
                  engine: _engine,
                  reducedMotion: _reduced,
                  repaint: Listenable.merge([_frame]),
                ),
              ),
            ),
          ),
        ],
      ),
    );
  }
}

// ============================================================================
// 绘制
// ============================================================================

class _Layer {
  const _Layer(this.f, this.fLite, this.r, this.g, this.b, this.a);

  final double f; // 正常宽度倍率
  final double fLite; // 低端机宽度倍率（0 = 关闭该层）
  final int r, g, b;
  final double a;
}

class _TrailPainter extends CustomPainter {
  _TrailPainter({
    required this.engine,
    required this.reducedMotion,
    required Listenable repaint,
  }) : super(repaint: repaint);

  final TouchTrailEngine engine;
  final bool reducedMotion;

  static int _mix(int c, double t) => (c + (255 - c) * t).round();

  static List<_Layer> _layersFor(String style, int glow) {
    final star = style != 'blade';
    final r = (glow >> 16) & 0xFF;
    final g = (glow >> 8) & 0xFF;
    final b = glow & 0xFF;
    final midR = star ? _mix(r, 0.35) : r;
    final midG = star ? _mix(g, 0.35) : g;
    final midB = star ? _mix(b, 0.35) : b;
    final coreR = star ? _mix(r, 0.66) : 255;
    final coreG = star ? _mix(g, 0.66) : 255;
    final coreB = star ? _mix(b, 0.66) : 255;
    final hotR = star ? 255 : 240;
    final hotG = 255;
    final hotB = star ? 255 : 248;
    return <_Layer>[
      // 外层光晕
      _Layer(star ? 5.2 : 3.8, star ? 2.8 : 2.6, r, g, b, star ? 0.10 : 0.13),
      // 中层光晕
      _Layer(
        star ? 2.3 : 1.85,
        star ? 1.6 : 1.5,
        midR,
        midG,
        midB,
        star ? 0.28 : 0.34,
      ),
      // 核心
      _Layer(1.0, 1.0, coreR, coreG, coreB, star ? 0.92 : 0.95),
      // 极亮芯（lite 关闭）
      _Layer(0.42, 0.0, hotR, hotG, hotB, star ? 0.88 : 0.90),
    ];
  }

  void _starPath(Path p, double x, double y, double r) {
    final k = r * 0.16;
    p.reset();
    p.moveTo(x, y - r);
    p.quadraticBezierTo(x + k, y - k, x + r, y);
    p.quadraticBezierTo(x + k, y + k, x, y + r);
    p.quadraticBezierTo(x - k, y + k, x - r, y);
    p.quadraticBezierTo(x - k, y - k, x, y - r);
    p.close();
  }

  @override
  void paint(Canvas canvas, Size size) {
    final e = engine;
    final now = e.nowMs;
    e.prune(now);
    final m = e.build(now);
    if (m < 2) return;

    final path = Path();

    // 减弱动效：单条细线淡出
    if (reducedMotion) {
      path.moveTo(e.ax[0], e.ay[0]);
      for (var i = 1; i < m; i++) {
        path.lineTo(e.ax[i], e.ay[i]);
      }
      canvas.drawPath(
        path,
        Paint()
          ..style = PaintingStyle.stroke
          ..strokeWidth = 1.5
          ..strokeCap = StrokeCap.round
          ..strokeJoin = StrokeJoin.round
          ..color = const Color(0x9EE2EEE6),
      );
      return;
    }

    final settings = TouchTrailSettings.instance;
    final style = settings.style;
    final star = style != 'blade';
    final glow = settings.color;
    final layers = _layersFor(style, glow);

    final paint = Paint()
      ..style = PaintingStyle.fill
      ..blendMode = BlendMode.plus;

    for (final l in layers) {
      final f = e.lite ? l.fLite : l.f;
      if (f <= 0) continue;
      for (var i = 1; i < m; i++) {
        final al = (e.aa[i] * l.a).clamp(0.0, 1.0);
        if (al <= 0.003) continue;
        final h0 = e.hw[i - 1] * f, h1 = e.hw[i] * f;
        final x0 = e.ax[i - 1], y0 = e.ay[i - 1];
        final x1 = e.ax[i], y1 = e.ay[i];
        paint.color = Color.fromARGB((al * 255).round(), l.r, l.g, l.b);
        path.reset();
        path.moveTo(x0 + e.nx[i - 1] * h0, y0 + e.ny[i - 1] * h0);
        path.lineTo(x1 + e.nx[i] * h1, y1 + e.ny[i] * h1);
        path.lineTo(x1 - e.nx[i] * h1, y1 - e.ny[i] * h1);
        path.lineTo(x0 - e.nx[i - 1] * h0, y0 - e.ny[i - 1] * h0);
        path.close();
        canvas.drawPath(path, paint);
      }
    }

    // 星光：沿轨迹闪烁的四角星芒（非圆点；lite / reduced 不绘制）
    if (star && !e.lite) {
      final gr = (glow >> 16) & 0xFF;
      final gg = (glow >> 8) & 0xFF;
      final gb = glow & 0xFF;
      for (var i = 0; i < m; i++) {
        if (e.sp[i] == 0) continue;
        final tw = 0.5 + 0.5 * math.sin(now * 0.014 + e.ph[i]);
        final r =
            (2.4 + 4.0 * e.sz[i]) *
            (0.45 + 0.55 * tw) *
            (0.55 + 0.45 * e.aa[i]);
        final sa = e.aa[i] * (0.35 + 0.65 * tw);
        if (sa < 0.03) continue;
        // 星芒光晕
        _starPath(path, e.ax[i], e.ay[i], r * 2.0);
        paint.color = Color.fromARGB(
          ((sa * 0.30).clamp(0.0, 1.0) * 255).round(),
          gr,
          gg,
          gb,
        );
        canvas.drawPath(path, paint);
        // 星芒本体
        _starPath(path, e.ax[i], e.ay[i], r);
        paint.color = Color.fromARGB(
          ((sa * 0.95).clamp(0.0, 1.0) * 255).round(),
          255,
          255,
          255,
        );
        canvas.drawPath(path, paint);
      }
    }
  }

  @override
  bool shouldRepaint(covariant _TrailPainter oldDelegate) =>
      oldDelegate.reducedMotion != reducedMotion;
}

// ============================================================================
// 设置页嵌入块：轨迹样式 + 轨迹颜色
// ============================================================================

/// 设置页手势卡片里放在「显示轨迹」开关之后的两行：
/// 「轨迹样式」（星光 / 刀光）与「轨迹颜色」（6 色色板）。
class TrailSettingsTiles extends StatelessWidget {
  const TrailSettingsTiles({super.key});

  static const double _labelWidth = 84.0;
  static const TextStyle _labelStyle = TextStyle(
    fontSize: 12,
    color: Color(0xFFB9C1CE),
  );

  @override
  Widget build(BuildContext context) {
    final s = TouchTrailSettings.instance;
    return AnimatedBuilder(
      animation: s,
      builder: (context, _) => Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Padding(
            padding: const EdgeInsets.symmetric(vertical: 4),
            child: Row(
              children: [
                const SizedBox(
                  width: _labelWidth,
                  child: Text('轨迹样式', style: _labelStyle),
                ),
                Expanded(
                  child: Wrap(
                    spacing: 6,
                    runSpacing: 6,
                    children: [
                      _styleChip(s, 'star', '星光'),
                      _styleChip(s, 'blade', '刀光'),
                    ],
                  ),
                ),
              ],
            ),
          ),
          Padding(
            padding: const EdgeInsets.symmetric(vertical: 6),
            child: Row(
              children: [
                const SizedBox(
                  width: _labelWidth,
                  child: Text('轨迹颜色', style: _labelStyle),
                ),
                Expanded(
                  child: Wrap(
                    spacing: 8,
                    runSpacing: 8,
                    children: [
                      for (final (argb, _) in TouchTrailSettings.palette)
                        GestureDetector(
                          onTap: () => s.setColor(argb),
                          child: Container(
                            width: 24,
                            height: 24,
                            decoration: BoxDecoration(
                              color: Color(argb),
                              shape: BoxShape.circle,
                              border: Border.all(
                                color: s.color == argb
                                    ? Colors.white
                                    : Colors.transparent,
                                width: 2,
                              ),
                            ),
                          ),
                        ),
                    ],
                  ),
                ),
              ],
            ),
          ),
        ],
      ),
    );
  }

  Widget _styleChip(TouchTrailSettings s, String key, String text) {
    final on = s.style == key;
    return GestureDetector(
      onTap: () => s.setStyle(key),
      child: Container(
        padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 5),
        decoration: BoxDecoration(
          color: on
              ? const Color(0xFF2D6BFF).withValues(alpha: 0.22)
              : const Color(0xFF0D0F13),
          borderRadius: BorderRadius.circular(14),
          border: Border.all(
            color: on ? const Color(0xFF2D6BFF) : const Color(0xFF2A2F3A),
          ),
        ),
        child: Text(
          text,
          style: TextStyle(
            fontSize: 11,
            fontWeight: FontWeight.w600,
            color: on ? const Color(0xFF9DBBFF) : const Color(0xFF7A8290),
          ),
        ),
      ),
    );
  }
}

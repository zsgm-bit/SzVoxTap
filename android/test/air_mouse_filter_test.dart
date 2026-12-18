import 'package:flutter_test/flutter_test.dart';
import 'package:szvoxtap_app/services/air_mouse_filter.dart';

/// 用固定节拍跑一段「恒定角速度」的输入，返回每次 flush 的 dx 序列。
List<int> _run({
  required double radPerSec,
  required int durationMs,
  int sampleMs = 5,
  int flushMs = 10,
  double sensitivity = 2.6,
  double smoothing = 0.55,
  bool vertical = false,
}) {
  final f = AirMouseFilter();
  final out = <int>[];
  var elapsed = 0;
  var sinceFlush = 0;
  while (elapsed < durationMs) {
    final dt = sampleMs / 1000.0;
    f.add(
      vertical ? 0 : radPerSec,
      vertical ? radPerSec : 0,
      dt,
      sensitivity: sensitivity,
      smoothing: smoothing,
    );
    elapsed += sampleMs;
    sinceFlush += sampleMs;
    if (sinceFlush >= flushMs) {
      sinceFlush = 0;
      final (dx, dy) = f.take();
      out.add(vertical ? dy : dx);
    }
  }
  return out;
}

void main() {
  group('AirMouseFilter', () {
    test('静止时零漂移：不发任何位移', () {
      final out = _run(radPerSec: 0, durationMs: 1500);
      expect(out.every((v) => v == 0), isTrue,
          reason: '静止输入不应该产生光标移动');
    });

    test('慢速移动连续输出，不出现长时间空档', () {
      // 0.05 rad/s ≈ 手腕极慢平移，旧实现会在死区边界反复归零
      final out = _run(radPerSec: 0.05, durationMs: 1500);
      // 丢掉前 200ms 的滤波器预热
      final steady = out.skip(20).toList();
      // 新加速曲线低速 0.3x 精细，累计量约为旧弹道曲线的 1/3；
      // 但必须仍有连续位移（不能因死区归零）。
      expect(steady.reduce((a, b) => a + b), greaterThan(15),
          reason: '慢速也要有累计位移');

      var run = 0;
      var maxRun = 0;
      for (final v in steady) {
        if (v == 0) {
          run++;
          if (run > maxRun) maxRun = run;
        } else {
          run = 0;
        }
      }
      // 1px 量化必然有零星 0 帧。新曲线低速 0.3x 精细，极慢速（0.05rad/s）
      // 下每 ~10 帧才凑够 1px，偶发 4~5 帧空档属预期；但不能连续空 6 帧
      //（=60ms 不动）以上，否则手感明显卡顿。
      expect(maxRun, lessThanOrEqualTo(5),
          reason: '慢速移动出现 $maxRun 个连续空帧，手感会一顿一顿');
    });

    test('采样间隔抖动不影响总位移', () {
      double total(List<int> xs) => xs.fold(0, (a, b) => a + b.toDouble());

      final uniform = total(_run(radPerSec: 0.1, durationMs: 1000, sampleMs: 5));

      // 2ms / 14ms 交替（模拟传感器批量上报），平均间隔仍是 8ms
      final f = AirMouseFilter();
      var acc = 0.0;
      var elapsed = 0;
      var sinceFlush = 0;
      var i = 0;
      while (elapsed < 1000) {
        final ms = (i.isEven) ? 2 : 14;
        f.add(0.1, 0, ms / 1000.0, sensitivity: 2.6, smoothing: 0.55);
        elapsed += ms;
        sinceFlush += ms;
        i++;
        if (sinceFlush >= 10) {
          sinceFlush = 0;
          acc += f.take().$1;
        }
      }

      expect((acc - uniform).abs() / uniform, lessThan(0.2),
          reason: 'dt 抖动导致总位移从 $uniform 变成 $acc');
    });

    test('超长采样间隔不丢位移', () {
      // 旧实现在 dt > 40ms 时直接 return，那一段手部动作被整段丢弃
      final f = AirMouseFilter();
      // 先预热，让零偏/噪声稳定
      for (var i = 0; i < 40; i++) {
        f.add(0, 0, 0.005, sensitivity: 2.6, smoothing: 0.55);
      }
      f.take();
      f.add(0.2, 0, 0.045, sensitivity: 2.6, smoothing: 0.55);
      final (dx, _) = f.take();
      expect(dx, greaterThan(0), reason: '45ms 的采样间隔不该丢掉这段位移');
    });

    test('灵敏度线性生效', () {
      double total(List<int> xs) => xs.fold(0, (a, b) => a + b.toDouble());
      final a = total(_run(radPerSec: 0.2, durationMs: 800, sensitivity: 2.6));
      final b = total(_run(radPerSec: 0.2, durationMs: 800, sensitivity: 5.2));
      expect(b / a, closeTo(2.0, 0.15));
    });

    test('垂直轴同样有输出', () {
      final out = _run(radPerSec: 0.08, durationMs: 800, vertical: true);
      expect(out.reduce((a, b) => a + b), greaterThan(0));
    });

    test('软死区在阈值附近连续', () {
      const dz = 0.01;
      final below = AirMouseFilter.gate(dz * 0.999, dz);
      final above = AirMouseFilter.gate(dz * 1.001, dz);
      expect(below, 0);
      expect(above.abs(), lessThan(1e-4), reason: '越过阈值不应出现跳变');
      // 单调性：输入越大输出越大
      var prev = 0.0;
      for (var v = dz; v < dz * 4; v += dz * 0.1) {
        final g = AirMouseFilter.gate(v, dz);
        expect(g, greaterThanOrEqualTo(prev - 1e-9));
        prev = g;
      }
    });

    test('恒定零偏会被自动吃掉，不会持续漂移', () {
      // 手机陀螺静止时输出 0.022 rad/s（≈1.3°/s）的恒定零偏：
      // 高于静止阈值，若按「低于阈值才学零偏」的逻辑会被当成真实转动，
      // 结果就是光标每秒稳定飘 50px，用户只能反复往回找。
      final f = AirMouseFilter();
      var total = 0;
      for (var i = 0; i < 2000; i++) {
        f.add(0.022, 0, 0.005, sensitivity: 2.6, smoothing: 0.55);
        final (dx, _) = f.take();
        total += dx;
      }
      // 前 300ms 的判定窗口内允许有少量漂移，之后必须停住
      expect(total.abs(), lessThan(40),
          reason: '10 秒累计漂了 $total px，零偏没被吃掉');
    });

    test('零偏学习不会吃掉真实的慢速平移', () {
      final out = _run(radPerSec: 0.05, durationMs: 2000);
      final steady = out.skip(20).toList();
      final half = steady.length ~/ 2;
      final first = steady.take(half).reduce((a, b) => a + b);
      final second = steady.skip(half).reduce((a, b) => a + b);
      // 如果慢速平移被当成零偏学掉，后半段会明显衰减甚至归零
      expect(second, greaterThan(first * 0.7),
          reason: '后半段位移 $second px 相比前半段 $first px 明显衰减，慢速被误判成零偏');
      // 新曲线低速 0.3x，绝对量约为旧值 1/3，但后半段不能衰减到接近零。
      expect(second, greaterThan(10), reason: '慢速平移后半段几乎没有位移');
    });

    test('重定位后残留速度立即归零', () {
      final f = AirMouseFilter();
      // 先给一段真实转动，让平滑状态里有残留速度
      for (var i = 0; i < 40; i++) {
        f.add(0.4, 0, 0.005, sensitivity: 2.6, smoothing: 0.55);
      }
      f.reanchor();
      final (dx, dy) = f.take();
      expect(dx, 0, reason: '重定位后亚像素余量应清空');
      expect(dy, 0);
      // 锚定后输入同样的原始值（手机保持当前姿态）不应再产生位移
      var moved = 0;
      for (var i = 0; i < 200; i++) {
        f.add(0.4, 0, 0.005, sensitivity: 2.6, smoothing: 0.55);
        moved += f.take().$1;
      }
      expect(moved, 0, reason: '锚定后保持姿态仍在移动，说明零偏没写成当前读数');
    });
  });

  group('锚定语义拆分', () {
    test('松手不写零偏，只清残速与余量', () {
      final f = AirMouseFilter();
      for (var i = 0; i < 40; i++) {
        f.add(0.4, 0, 0.005, sensitivity: 2.6, smoothing: 0.55);
      }
      final biasBefore = f.biasH;
      f.reanchorOnRelease();
      expect(f.biasH, biasBefore, reason: '松手瞬间机身还在转，写 bias 会把甩腕当成零点');
      final (dx, dy) = f.take();
      expect(dx, 0);
      expect(dy, 0);
      // 松手后机身回到静止（真实场景）：不应再产生任何位移，也不应「隔几秒跳一下」
      var moved = 0;
      for (var i = 0; i < 200; i++) {
        f.add(0.0, 0, 0.005, sensitivity: 2.6, smoothing: 0.55);
        moved += f.take().$1.abs();
      }
      expect(moved, 0, reason: '松手后保持静止仍在漂，说明残速/余量没清干净');
      expect(f.biasH.abs(), lessThan(0.01),
          reason: '静止期零偏应收敛到接近 0，而不是停在甩腕时的读数');
    });

    test('按下时静止才锚定；甩腕中按下不写零偏', () {
      final moving = AirMouseFilter();
      for (var i = 0; i < 20; i++) {
        moving.add(0.5, 0, 0.005, sensitivity: 2.6, smoothing: 0.55);
      }
      final before = moving.biasH;
      final anchored = moving.reanchorOnArm();
      expect(anchored, isFalse, reason: 'quietMs 未达标，不该判定为静止');
      expect(moving.biasH, before, reason: '甩腕中按下不应把瞬时角速度写成零偏');

      final still = AirMouseFilter();
      for (var i = 0; i < 60; i++) {
        still.add(0.004, 0, 0.005, sensitivity: 2.6, smoothing: 0.55);
      }
      expect(still.quietMs, greaterThanOrEqualTo(300));
      expect(still.reanchorOnArm(), isTrue);
      expect(still.biasH, closeTo(0.004, 1e-9));
    });

    test('甩腕后短暂 100ms 低幅窗口不算静止（按住期间不回收，判据必须保守）', () {
      final f = AirMouseFilter();
      for (var i = 0; i < 40; i++) {
        f.add(0.5, 0, 0.005, sensitivity: 2.6, smoothing: 0.55);
      }
      // 突然停 100ms：幅度安静但没达到 300ms 驻留
      for (var i = 0; i < 20; i++) {
        f.add(0.0, 0, 0.005, sensitivity: 2.6, smoothing: 0.55);
      }
      expect(f.quietMs, greaterThanOrEqualTo(100));
      expect(f.quietMs, lessThan(300));
      final before = f.biasH;
      expect(f.reanchorOnArm(), isFalse,
          reason: '100ms 低幅窗口不该被当成静止锚点，否则误写会污染整次操控');
      expect(f.biasH, before);
    });

    test('settleAnchor 逐帧限幅回收：0.05 的零偏在 1 秒内基本吃掉', () {
      final f = AirMouseFilter();
      f.biasH = 0.05; // 模拟一次误锚 / 温漂
      var frames = 0;
      var maxStep = 0.0;
      while (frames < 200) {
        final prev = f.biasH;
        f.add(0, 0, 0.005, sensitivity: 2.6, smoothing: 0.55);
        f.settleAnchor();
        final step = (f.biasH - prev).abs();
        if (step > maxStep) maxStep = step;
        if (f.biasH.abs() < 0.002) break;
        frames++;
      }
      expect(maxStep, lessThanOrEqualTo(AirMouseFilter.settleMaxStep + 1e-12),
          reason: '单帧步长必须限幅，否则一帧噪声就能把零偏带偏');
      expect(frames * 5, lessThan(1000),
          reason: '逐帧回收：$frames 帧（${frames * 5}ms）应远小于按 3s 节流所需的 37.5s');
      expect(f.biasH.abs(), lessThan(0.002));
    });
  });

  group('A 方案轴映射（z→水平，x→垂直，忽略 y）', () {
    test('只转 z：水平有位移，垂直位移为 0', () {
      final axes = AirMouseFilter.mapAxes(0, 0, 0.5);
      expect(axes.h, -0.5);
      expect(axes.v, 0);

      final f = AirMouseFilter();
      var dyTotal = 0;
      var dxTotal = 0;
      for (var i = 0; i < 200; i++) {
        f.add(axes.h, axes.v, 0.005, sensitivity: 2.6, smoothing: 0.55);
        final (dx, dy) = f.take();
        dxTotal += dx;
        dyTotal += dy;
      }
      expect(dyTotal, 0);
      expect(dxTotal.abs(), greaterThan(0));
    });

    test('只转 x：水平位移为 0，垂直有位移', () {
      final axes = AirMouseFilter.mapAxes(0.5, 0, 0);
      expect(axes.h, 0);
      expect(axes.v, -0.5);

      final f = AirMouseFilter();
      var dxTotal = 0;
      var dyTotal = 0;
      for (var i = 0; i < 200; i++) {
        f.add(axes.h, axes.v, 0.005, sensitivity: 2.6, smoothing: 0.55);
        final (dx, dy) = f.take();
        dxTotal += dx;
        dyTotal += dy;
      }
      expect(dxTotal, 0);
      expect(dyTotal, lessThan(0));
    });

    test('只转 y 不产生任何位移', () {
      final axes = AirMouseFilter.mapAxes(0, 0.8, 0);
      expect(axes.h, 0);
      expect(axes.v, 0);

      final f = AirMouseFilter();
      var total = 0;
      for (var i = 0; i < 200; i++) {
        f.add(axes.h, axes.v, 0.005, sensitivity: 2.6, smoothing: 0.55);
        final (dx, dy) = f.take();
        total += dx.abs() + dy.abs();
      }
      expect(total, 0);
    });

    test('invertY 只翻转垂直轴，不影响水平轴', () {
      final normal = AirMouseFilter.mapAxes(0.4, 0.9, 0.3);
      final inverted =
          AirMouseFilter.mapAxes(0.4, 0.9, 0.3, invertY: true);
      expect(inverted.h, normal.h);
      expect(inverted.v, -normal.v);
    });
  });
}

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
      expect(steady.reduce((a, b) => a + b), greaterThan(30),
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
      // 1px 量化必然有零星 0 帧，但不能连续空 3 帧（=30ms 不动）
      expect(maxRun, lessThanOrEqualTo(2),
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
  });
}

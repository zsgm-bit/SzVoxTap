import 'package:flutter_test/flutter_test.dart';
import 'package:szvoxtap_app/services/link_quality.dart';

void main() {
  DateTime now = DateTime(2026, 1, 1);
  LinkQualityTracker tracker() =>
      LinkQualityTracker(now: () => now);

  setUp(() => now = DateTime(2026, 1, 1));

  test('RTT 越过 120ms 判 weak，需连续 3 次 evaluate 才升级', () {
    final t = tracker();
    t.addRttSample(121);
    expect(t.rawQuality, LinkQuality.weak);
    expect(t.evaluate(), LinkQuality.good);
    expect(t.evaluate(), LinkQuality.good);
    expect(t.evaluate(), LinkQuality.weak);
  });

  test('RTT > 250ms / jitter > 80ms / 连续丢 3 次直接判 severe', () {
    final a = tracker()..addRttSample(251);
    expect(a.rawQuality, LinkQuality.severe);

    final b = tracker()
      ..addRttSample(50)
      ..addJitterSample(81);
    expect(b.rawQuality, LinkQuality.severe);

    final c = tracker();
    c.noteLoss();
    c.noteLoss();
    expect(c.rawQuality, LinkQuality.weak);
    c.noteLoss();
    expect(c.rawQuality, LinkQuality.severe);
  });

  test('丢包率 >5% 判 weak（成功包会重置连续丢包计数）', () {
    final t = tracker();
    for (var i = 0; i < 20; i++) {
      t.noteLoss();
      t.addRttSample(50);
    }
    expect(t.consecutiveLoss, 0);
    expect(t.lossRate, greaterThan(0.05));
    expect(t.rawQuality, LinkQuality.weak);
  });

  test('两项 weak 阈值同时越界升 severe', () {
    final t = tracker();
    t.addRttSample(121);
    t.addJitterSample(41);
    expect(t.rawQuality, LinkQuality.severe);
  });

  test('30 秒内重连 >=2 次判 weak，超过 30 秒的旧记录会过期', () {
    final t = tracker();
    t.noteReconnect();
    now = now.add(const Duration(seconds: 10));
    t.noteReconnect();
    expect(t.reconnectCount, 2);
    expect(t.rawQuality, LinkQuality.weak);

    now = now.add(const Duration(seconds: 31));
    expect(t.reconnectCount, 0);
    expect(t.rawQuality, LinkQuality.good);
  });

  test('降级需连续 5 次 evaluate；滞回避免边界抖动', () {
    final t = tracker();
    t.addRttSample(121);
    for (var i = 0; i < 3; i++) {
      t.evaluate();
    }
    expect(t.quality, LinkQuality.weak);

    t.reset(); // 只清样本，保留当前等级
    t.addRttSample(50);
    for (var i = 0; i < 4; i++) {
      expect(t.evaluate(), LinkQuality.weak);
    }
    expect(t.evaluate(), LinkQuality.good);
  });

  test('reset(toGood: true) 跳过降级滞回', () {
    final t = tracker();
    t.addRttSample(300);
    for (var i = 0; i < 3; i++) {
      t.evaluate();
    }
    expect(t.quality, LinkQuality.severe);
    t.reset(toGood: true);
    expect(t.evaluate(), LinkQuality.good);
  });
}

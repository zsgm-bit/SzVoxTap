import 'package:flutter_test/flutter_test.dart';
import 'package:szvoxtap_app/services/link_quality.dart';

void main() {
  DateTime now = DateTime(2026, 1, 1);
  LinkQualityTracker tracker({LinkProfile? profile}) =>
      LinkQualityTracker(now: () => now, profile: profile);

  setUp(() => now = DateTime(2026, 1, 1));

  group('阈值与场景校准', () {
    test('100ms 级延迟不算弱网；RTT > 180ms 才越 weak 阈', () {
      final t = tracker();
      t.addRttSample(100);
      expect(t.rawQuality, LinkQuality.good);
      t.addRttSample(181);
      expect(t.rawQuality, LinkQuality.good); // 单项不降级（抗噪）
    });

    test('串流 profile 阈值更严：RTT 130ms 在串流档越阈', () {
      final strict = tracker(profile: LinkProfile.streaming);
      strict.addRttSample(130);
      strict.addJitterSample(60); // 两项越 weak 阈
      expect(strict.rawQuality, LinkQuality.weak);

      final loose = tracker(profile: LinkProfile.meeting);
      loose.addRttSample(130);
      loose.addJitterSample(60);
      expect(loose.rawQuality, LinkQuality.good);
    });

    test('severe 阈值：RTT > 500ms / jitter > 160ms / 连续丢 4 次', () {
      final a = tracker()..addRttSample(501);
      expect(a.rawQuality, LinkQuality.severe);

      final b = tracker()
        ..addRttSample(50)
        ..addJitterSample(161);
      expect(b.rawQuality, LinkQuality.severe);

      final c = tracker();
      for (var i = 0; i < 3; i++) {
        c.noteLoss();
      }
      expect(c.rawQuality, LinkQuality.good);
      c.noteLoss();
      expect(c.rawQuality, LinkQuality.severe);
    });

    test('丢包率 > 9% 配合第二项才判 weak', () {
      final t = tracker();
      for (var i = 0; i < 20; i++) {
        t.noteLoss();
        t.addRttSample(50);
      }
      expect(t.consecutiveLoss, 0);
      expect(t.lossRate, greaterThan(0.09));
      expect(t.rawQuality, LinkQuality.good); // 仅丢包一项不降级
    });

    test('两项 weak 阈值同时越界判 weak（不再直接跳 severe）', () {
      final t = tracker();
      t.addRttSample(251);
      t.addJitterSample(90);
      expect(t.rawQuality, LinkQuality.weak);
    });

    test('30 秒内重连 >=3 次，配合第二项才判 weak；旧记录过期', () {
      final t = tracker();
      t.noteReconnect();
      now = now.add(const Duration(seconds: 10));
      t.noteReconnect();
      now = now.add(const Duration(seconds: 10));
      t.noteReconnect();
      t.addRttSample(200); // 第二项：RTT 越阈
      expect(t.reconnectCount, 3);
      expect(t.rawQuality, LinkQuality.weak);

      now = now.add(const Duration(seconds: 31));
      expect(t.reconnectCount, 0);
      expect(t.rawQuality, LinkQuality.good);
    });
  });

  group('降级与恢复确认态', () {
    test('降级更早：连续 2 次 evaluate 即降级', () {
      final t = tracker();
      t.addRttSample(251);
      t.addJitterSample(90); // 两项越阈
      expect(t.evaluate(), LinkQuality.good);
      expect(t.evaluate(), LinkQuality.weak);
    });

    test('禁止橙/红直接跳灰：必须经过 recovering 且连续 4 周期 + 5s', () {
      final t = tracker();
      t.addRttSample(251);
      t.addJitterSample(90);
      t.evaluate();
      t.evaluate();
      expect(t.quality, LinkQuality.weak);

      // 指标恢复良好
      t.addRttSample(50);
      t.reset(); // 只清样本，保留 weak 等级
      for (var i = 0; i < 4; i++) {
        t.addRttSample(50);
        t.evaluate();
      }
      // 4 次确认后进入 recovering，但时长未满 5s
      expect(t.quality, LinkQuality.recovering);
      expect(t.evaluate(), LinkQuality.recovering);

      // 时间推进到 5s 以上
      now = now.add(const Duration(seconds: 6));
      t.addRttSample(50);
      expect(t.evaluate(), LinkQuality.good);
    });

    test('恢复确认中指标回弹：退回原降级态而非跳灰', () {
      final t = tracker();
      t.addRttSample(251);
      t.addJitterSample(90);
      t.evaluate();
      t.evaluate();
      expect(t.quality, LinkQuality.weak);

      t.addRttSample(50);
      for (var i = 0; i < 4; i++) {
        t.addRttSample(50);
        t.evaluate();
      }
      expect(t.quality, LinkQuality.recovering);

      // 指标回弹
      t.addRttSample(251);
      t.addJitterSample(90);
      t.evaluate();
      expect(t.quality, LinkQuality.weak);
    });

    test('severe 恢复同样必须经过 recovering', () {
      final t = tracker();
      t.addRttSample(601);
      t.evaluate();
      t.evaluate();
      expect(t.quality, LinkQuality.severe);

      t.addRttSample(50);
      for (var i = 0; i < 4; i++) {
        t.addRttSample(50);
        t.evaluate();
      }
      expect(t.quality, LinkQuality.recovering);
      now = now.add(const Duration(seconds: 6));
      t.addRttSample(50);
      expect(t.evaluate(), LinkQuality.good);
    });

    test('reset(toGood: true) 跳过恢复确认，直接回 good', () {
      final t = tracker();
      t.addRttSample(700);
      t.evaluate();
      t.evaluate();
      expect(t.quality, LinkQuality.severe);
      t.reset(toGood: true);
      expect(t.evaluate(), LinkQuality.good);
    });
  });
}

import 'package:flutter_test/flutter_test.dart';
import 'package:szvoxtap_app/services/link_quality.dart';
import 'package:szvoxtap_app/services/weak_net.dart';

void main() {
  group('指针帧序号与累计位移快照', () {
    test('stamp 产生单调 ps 与累计 ax/ay', () {
      final f = PointerFrame();
      expect(f.stamp(3, -2), {'ps': 1, 'ax': 3, 'ay': -2});
      expect(f.stamp(-1, 4), {'ps': 2, 'ax': 2, 'ay': 2});
      expect(f.stamp(0, 0), {'ps': 3, 'ax': 2, 'ay': 2});
      expect(f.seq, 3);
      expect(f.accX, 2);
      expect(f.accY, 2);
    });

    test('reset 后从 1/0 重新计数（重连与恢复）', () {
      final f = PointerFrame();
      f.stamp(9, 9);
      f.reset();
      expect(f.stamp(1, 1), {'ps': 1, 'ax': 1, 'ay': 1});
    });

    test('5% 丢包下位移总量守恒（累计快照不因丢帧少算）', () {
      // 模拟 100 帧，丢掉其中 5 帧；累计快照仍等于“全部已发帧”之和，
      // 电脑端靠最后一帧的 ax/ay 即可对齐基线，无需回放丢失的增量。
      final sent = PointerFrame();
      var sumX = 0;
      var sumY = 0;
      // 含最后一帧 100：收到的最后一帧 ps<100，但快照已含该帧之前所有帧的位移。
      final dropped = <int>{3, 17, 41, 62, 100};
      Map<String, int>? lastReceived;
      var lastReceivedAccX = 0;
      var lastReceivedAccY = 0;
      for (var i = 1; i <= 100; i++) {
        final dx = i.isEven ? 2 : -1;
        final dy = 1;
        final stamp = sent.stamp(dx, dy);
        sumX += dx;
        sumY += dy;
        if (!dropped.contains(i)) {
          lastReceived = stamp;
          lastReceivedAccX = sumX;
          lastReceivedAccY = sumY;
        }
      }
      // 手机侧累计值 == 全部发出帧的真实总和（含被网络丢掉的帧）
      expect(sent.accX, sumX);
      expect(sent.accY, sumY);
      // 收到的最后一帧 ps<100，其 ax/ay 已包含此前所有丢失帧的位移（含 3/17/41/62）；
      // 电脑端据此把基线对齐到该快照即可，无需回放任何丢失帧。
      expect(lastReceived!['ps'], lessThan(100));
      expect(lastReceived['ax'], lastReceivedAccX);
      expect(lastReceived['ay'], lastReceivedAccY);
      expect(lastReceived['ax'], isNot(sent.accX)); // 帧 100 的位移只在手机侧累计
    });
  });

  group('弱网节奏参数', () {
    test('weak 档合并间隔更长、包数更少但位移逻辑不变', () {
      expect(WeakNetPacing.flushIntervalMs(LinkQuality.good), 8);
      expect(WeakNetPacing.flushIntervalMs(LinkQuality.weak), greaterThan(8));
      expect(WeakNetPacing.airSendMs(LinkQuality.weak),
          greaterThan(WeakNetPacing.airSendMs(LinkQuality.good)));
      expect(WeakNetPacing.weakMode(LinkQuality.weak), isTrue);
      expect(WeakNetPacing.weakMode(LinkQuality.good), isFalse);
      expect(WeakNetPacing.weakMode(LinkQuality.severe), isFalse);
    });
  });
}

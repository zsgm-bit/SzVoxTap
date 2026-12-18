import 'package:flutter_test/flutter_test.dart';
import 'package:szvoxtap_app/services/pointer_mapping.dart';

void main() {
  group('加速曲线 g(v)', () {
    test('低速 0.3x 精细、中速约 1:1、高速 3.5x 跨屏', () {
      const m = PointerMapping();
      expect(m.curve(0), closeTo(0.3, 0.001));
      final mid = m.curve(0.5 * m.refSpeed);
      expect(mid, greaterThan(0.9));
      expect(mid, lessThan(1.1));
      expect(m.curve(m.refSpeed), closeTo(3.5, 0.001));
    });

    test('曲线单调递增且被 min/max 夹住', () {
      const m = PointerMapping();
      expect(m.curve(-1), closeTo(0.3, 0.001));
      expect(m.curve(999), closeTo(3.5, 0.001));
      for (var i = 1; i <= 20; i++) {
        expect(m.curve(i / 10), greaterThanOrEqualTo(m.curve((i - 1) / 10)));
      }
    });

    test('低速段增益远小于高速段（优先精细）', () {
      const m = PointerMapping();
      final slow = m.curve(0.2 * m.refSpeed);
      final fast = m.curve(0.9 * m.refSpeed);
      expect(fast / slow, greaterThan(3));
    });
  });

  group('屏幕归一化', () {
    test('归一化因子 k = 电脑对角线 / 手机对角线', () {
      const m = PointerMapping(displayDiagonal: 2203, rawDiagonal: 1080);
      expect(m.k, closeTo(2203 / 1080, 0.001));
    });

    test('触控板位移按屏幕比例映射，小屏不会飘', () {
      const small = PointerMapping(displayDiagonal: 2203, rawDiagonal: 800);
      const large = PointerMapping(displayDiagonal: 2203, rawDiagonal: 1400);
      // 同样的手指位移 100px：手机屏越小，映射到电脑的位移越大。
      expect(small.touchpadDelta(100), greaterThan(large.touchpadDelta(100)));
    });

    test('用户相对增益夹在 ±20%', () {
      const high = PointerMapping(userGain: 9);
      const low = PointerMapping(userGain: -9);
      expect(high.gUser, closeTo(1.2, 0.001));
      expect(low.gUser, closeTo(0.8, 0.001));
    });
  });

  group('拖拽锁', () {
    test('拖拽期间始终返回冻结映射，释放后恢复动态', () {
      final lock = DragMappingLock();
      const frozen = PointerMapping(displayDiagonal: 1000, rawDiagonal: 800);
      const live = PointerMapping(displayDiagonal: 3000, rawDiagonal: 800);
      expect(lock.resolve(live).displayDiagonal, 3000);
      lock.lock(frozen);
      expect(lock.locked, isTrue);
      expect(lock.resolve(live).displayDiagonal, 1000);
      lock.unlock();
      expect(lock.resolve(live).displayDiagonal, 3000);
    });
  });
}

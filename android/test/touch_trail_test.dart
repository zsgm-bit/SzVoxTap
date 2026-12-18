import 'package:flutter_test/flutter_test.dart';
import 'package:szvoxtap_app/widgets/touch_trail.dart';

void main() {
  test('engine 采样并在抬起后仍有残留尾迹，清空后不出帧', () {
    final engine = TouchTrailEngine();
    expect(engine.needsFrame, isFalse);
    expect(engine.build(engine.nowMs), 0);

    engine.down(const Offset(10, 10));
    expect(engine.needsFrame, isTrue);
    // 单点未滑动：build 只有 1 个点，不绘制
    expect(engine.build(engine.nowMs), 1);

    // 跨度 > 16px 强制采样，并触发插值补点
    engine.move(const Offset(90, 10));
    final m = engine.build(engine.nowMs);
    expect(m, greaterThanOrEqualTo(2));

    engine.up();
    expect(engine.needsFrame, isTrue); // 仍有尾迹
    engine.clear();
    expect(engine.needsFrame, isFalse);
  });

  test('cancel 把残留点寿命收束到 220ms 内', () {
    final engine = TouchTrailEngine();
    engine.down(const Offset(0, 0));
    engine.move(const Offset(40, 0));
    engine.up();
    engine.cancel();
    // 只需等待超过 220ms，尾迹全部过期
    final later = engine.nowMs + 240;
    engine.prune(later);
    expect(engine.needsFrame, isFalse);
  });
}

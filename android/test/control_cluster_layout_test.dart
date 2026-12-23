import 'package:flutter_test/flutter_test.dart';
import 'package:material_ui/material_ui.dart';
import 'package:szvoxtap_app/widgets/control_cluster.dart';

void main() {
  Future<void> pumpAt(
    WidgetTester tester, {
    required double height,
    double width = 364,
  }) async {
    await tester.pumpWidget(
      MaterialApp(
        home: Scaffold(
          body: Center(
            child: SizedBox(
              width: width,
              height: height,
              child: const ControlCluster(),
            ),
          ),
        ),
      ),
    );
    await tester.pumpAndSettle();
  }

  Finder homeKey() => find
      .ancestor(of: find.text('Home'), matching: find.byType(Container))
      .first;

  testWidgets('键盘区高度变化时左右键保持基准大小，不随高度变大；高度不足时等比缩小且不溢出', (tester) async {
    const baseDpad = 364 * 0.56; // 203.84
    const baseSideW = (364 - baseDpad - 12) / 2; // 74.08
    const baseKeyH = (baseDpad - 18) / 4; // 46.46
    const baseColH = baseKeyH * 4 + 18;

    // 高度充足（触控板缩小）：圆盘与侧键都保持基准尺寸，不放大
    await pumpAt(tester, height: 380);
    expect(tester.takeException(), isNull);
    final bigDpad = tester.getSize(find.byType(MacDpad));
    expect(bigDpad.width, closeTo(baseDpad, 0.1));
    expect(bigDpad.height, closeTo(baseDpad, 0.1));
    final bigHome = tester.getSize(homeKey());
    expect(bigHome.width, closeTo(baseSideW, 0.1));
    expect(bigHome.height, closeTo(baseKeyH, 0.1));

    // 更高时也不放大
    await pumpAt(tester, height: 520);
    expect(tester.takeException(), isNull);
    expect(tester.getSize(find.byType(MacDpad)).width, closeTo(baseDpad, 0.1));
    expect(tester.getSize(homeKey()).height, closeTo(baseKeyH, 0.1));
    expect(tester.getSize(homeKey()).width, closeTo(baseSideW, 0.1));

    // 高度不足（输入框多行撑高）时等比缩小，不溢出
    await pumpAt(tester, height: 120);
    expect(tester.takeException(), isNull);
    const scale = 120 / baseColH;
    final smallDpad = tester.getSize(find.byType(MacDpad));
    final smallHome = tester.getSize(homeKey());
    expect(smallDpad.width, closeTo(baseDpad * scale, 0.1));
    expect(smallHome.height, closeTo(baseKeyH * scale, 0.1));
    expect(smallHome.width, closeTo(baseSideW * scale, 0.1));

    // 高度极小也不抛溢出异常
    await pumpAt(tester, height: 80);
    expect(tester.takeException(), isNull);
    await pumpAt(tester, height: 0);
    expect(tester.takeException(), isNull);

    // 超宽屏（如平板 800 宽）：键盘区限宽 552 居中，圆盘封顶 300，
    // 侧键与圆盘等高不再被 Row 拉开
    await pumpAt(tester, height: 420, width: 800);
    expect(tester.takeException(), isNull);
    final wideDpad = tester.getSize(find.byType(MacDpad));
    final wideHome = tester.getSize(homeKey());
    expect(wideDpad.width, closeTo(300, 0.1));
    expect(wideHome.height, closeTo((300 - 18) / 4, 0.1));
    expect(wideHome.width, closeTo(120, 0.1));
    final wideDpadRect = tester.getRect(find.byType(MacDpad));
    expect(wideDpadRect.center.dx, closeTo(400, 0.5));
    final wideHomeRect = tester.getRect(homeKey());
    expect(wideHomeRect.left, closeTo((800 - 552) / 2, 0.5));
    expect(wideHomeRect.top, closeTo(wideDpadRect.top, 0.5));
    final tabRect = tester.getRect(
      find
          .ancestor(of: find.text('Tab'), matching: find.byType(Container))
          .first,
    );
    expect(tabRect.bottom, closeTo(wideDpadRect.bottom, 0.5));
  });
}

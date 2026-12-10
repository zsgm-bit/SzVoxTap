import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:szvoxtap_app/services/cursor_link.dart';

/// 光标回传（第 3 层）的判定逻辑。
///
/// 这里只测纯逻辑：卡边判定、归一化、回中指令下发。
/// 真机验证见 docs/飞鼠防漂移与找回_*.md。
void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  final link = CursorLink.instance;
  final sent = <String>[];

  /// 一帧回传
  void frame(double x, double y, {double w = 3840, double h = 1080}) {
    link.onCursor({'x': x, 'y': y, 'w': w, 'h': h});
  }

  setUp(() {
    sent.clear();
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
        .setMockMethodCallHandler(const MethodChannel('szvoxtap/native'), (
      call,
    ) async {
      if (call.method == 'ctrl.send') {
        sent.add((call.arguments as Map)['json'] as String);
        return true;
      }
      return null;
    });
    link.reset();
    link.onReanchor = null;
  });

  tearDown(() {
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
        .setMockMethodCallHandler(const MethodChannel('szvoxtap/native'), null);
  });

  testWidgets('坐标跟着动就不算卡边', (tester) async {
    for (var i = 0; i < 6; i++) {
      link.noteSent(30, 0);
      frame(100 + i * 30, 200);
    }
    expect(link.atEdge, isFalse);
    await tester.pump(const Duration(seconds: 3));
  });

  testWidgets('发出位移但坐标不动 3 个周期 → 判定卡边 + 自动重锚定', (tester) async {
    frame(3839, 500); // 先在右边缘
    var reanchored = 0;
    link.onReanchor = () => reanchored++;

    for (var i = 0; i < 3; i++) {
      link.noteSent(40, 0);
      frame(3839, 500); // 坐标一个像素都没变
    }

    expect(link.atEdge, isTrue);
    expect(link.hint, contains('边缘'));
    expect(reanchored, 1, reason: '卡边后要重锚定，反向转腕才立刻有响应');
    await tester.pump(const Duration(seconds: 3));
  });

  testWidgets('位移太小（只是抖动）不判卡边', (tester) async {
    frame(3839, 500);
    for (var i = 0; i < 6; i++) {
      link.noteSent(3, 0); // < 24px 阈值
      frame(3839, 500);
    }
    expect(link.atEdge, isFalse);
    await tester.pump(const Duration(seconds: 3));
  });

  testWidgets('卡边后坐标恢复移动 → 解除', (tester) async {
    frame(3839, 500);
    for (var i = 0; i < 3; i++) {
      link.noteSent(40, 0);
      frame(3839, 500);
    }
    expect(link.atEdge, isTrue);

    link.noteSent(40, 0);
    frame(3700, 500);
    expect(link.atEdge, isFalse);
    await tester.pump(const Duration(seconds: 3));
  });

  testWidgets('多屏：按虚拟桌面归一化，副屏坐标不会被夹到 1.0', (tester) async {
    frame(1920, 540); // 第二块屏的左边缘
    expect(link.nx, closeTo(0.5, 1e-9));
    expect(link.ny, closeTo(0.5, 1e-9));

    frame(3839, 1079); // 虚拟桌面右下角
    // 若按主屏 1920 归一化，这里会被夹成 1.0（光点永远贴最右）；
    // 按 3840 的虚拟桌面算则是 0.9997，留出了边界内的位置。
    expect(link.nx, closeTo(3839 / 3840, 1e-9));
    expect(link.ny, closeTo(1079 / 1080, 1e-9));
    expect(link.nx, lessThan(1.0));

    frame(-500, -500); // 异常值要被夹住，不能画出界
    expect(link.nx, 0.0);
    expect(link.ny, 0.0);
    await tester.pump(const Duration(seconds: 3));
  });

  testWidgets('一键回中会下发 set:center', (tester) async {
    final ok = await link.recenter();
    expect(ok, isTrue);
    expect(sent.single, contains('"set":"center"'));
    expect(link.atEdge, isFalse);
    await tester.pump(const Duration(seconds: 3));
  });
}

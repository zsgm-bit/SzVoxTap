import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:szvoxtap_app/services/hid_service.dart';

/// 触控板慢速移动的回归测试。
///
/// 历史 bug：`move()` 每次都对增量 `round()`，慢速拖动时单个事件不足 1px，
/// 小数部分被反复丢弃，手指连续移动、箭头却一顿一顿地跳。
/// 现在改为累积亚像素余量，攒够 1px 再发，总位移必须守恒。
void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  const channel = MethodChannel('szvoxtap/native');
  late List<List<int>> moves;

  setUp(() {
    moves = <List<int>>[];
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
        .setMockMethodCallHandler(channel, (call) async {
      if (call.method == 'hid.move') {
        final args = Map<String, dynamic>.from(call.arguments as Map);
        moves.add(<int>[args['dx'] as int, args['dy'] as int]);
      }
      return null;
    });
  });

  tearDown(() {
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
        .setMockMethodCallHandler(channel, null);
  });

  test('慢速移动：每次 0.1px 也能攒出位移，不再被丢弃', () async {
    final hid = HidService.instance;
    hid.setSensitivity(1.0);
    hid.resetPointerRemainder();
    moves.clear();

    // 旧实现每次 round(0.1)=0，40 个事件一个都发不出去（总位移 0）
    for (var i = 0; i < 40; i++) {
      await hid.move(0.1, 0);
    }
    final after40 = moves.fold<int>(0, (s, m) => s + m[0]);
    expect(after40, greaterThanOrEqualTo(3), reason: '40×0.1≈4px，不能是 0');

    // 余量继续累积，再走 5 个事件必然补满第 4px
    for (var i = 0; i < 5; i++) {
      await hid.move(0.1, 0);
    }
    final total = moves.fold<int>(0, (s, m) => s + m[0]);
    expect(total, 4, reason: '45×0.1=4.5px，取整应为 4px');
    expect(moves.length, lessThanOrEqualTo(4), reason: '应合并成少量 1px 步进');
  });

  test('慢速移动的步进是连续的，不会长时间空档', () async {
    final hid = HidService.instance;
    hid.setSensitivity(1.0);
    hid.resetPointerRemainder();
    moves.clear();

    var emittedAt = <int>[];
    for (var i = 0; i < 100; i++) {
      final before = moves.length;
      await hid.move(0.25, 0);
      if (moves.length > before) emittedAt.add(i);
    }
    expect(emittedAt.length, 25, reason: '100×0.25px=25px');
    // 相邻两次发出之间最多间隔 4 个事件（1/0.25），不会出现几十个事件的空档
    for (var i = 1; i < emittedAt.length; i++) {
      expect(emittedAt[i] - emittedAt[i - 1], lessThanOrEqualTo(5));
    }
  });

  test('灵敏度线性生效', () async {
    final hid = HidService.instance;
    // DPI 600 → 倍率 600/200 = 3.0x
    hid.setSensitivity(3.0);
    hid.resetPointerRemainder();
    moves.clear();
    await hid.move(10, 5);
    expect(moves.fold<int>(0, (s, m) => s + m[0]), 30);
    expect(moves.fold<int>(0, (s, m) => s + m[1]), 15);
  });

  test('单次大位移按 ±127 分段', () async {
    final hid = HidService.instance;
    hid.setSensitivity(1.0);
    hid.resetPointerRemainder();
    moves.clear();
    await hid.move(300, 0);
    expect(moves.length, 3);
    expect(moves.map((m) => m[0]).reduce((a, b) => a + b), 300);
    for (final m in moves) {
      expect(m[0].abs(), lessThanOrEqualTo(127));
    }
  });

  test('resetPointerRemainder 丢弃未发出的余量', () async {
    final hid = HidService.instance;
    hid.setSensitivity(1.0);
    hid.resetPointerRemainder();
    moves.clear();
    await hid.move(0.6, 0);      // 攒 0.6，不发
    expect(moves, isEmpty);
    hid.resetPointerRemainder();
    await hid.move(0.6, 0);      // 重新攒 0.6，仍不发
    expect(moves, isEmpty);
  });
}

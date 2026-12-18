import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:szvoxtap_app/services/hid_service.dart';

/// 回归：语音开始 / 屏幕旋转时触控板会做防御性释放。
/// 旧实现无条件给电脑发 left/right/middle 三个「抬起」，
/// 电脑端把孤立的 right-up 当成右键点击 —— 只按语音键就会弹出右键菜单。
void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  const channel = MethodChannel('szvoxtap/native');
  late List<String> sent; // "button:down" / "button:up"

  setUp(() {
    sent = <String>[];
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
        .setMockMethodCallHandler(channel, (call) async {
      if (call.method == 'hid.button') {
        final args = Map<String, dynamic>.from(call.arguments as Map);
        sent.add('${args['button']}:${args['down'] == true ? 'down' : 'up'}');
      }
      return null;
    });
  });

  tearDown(() async {
    await HidService.instance.releaseHeldButtons();
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
        .setMockMethodCallHandler(channel, null);
  });

  test('没有按下的键不发抬起：语音让路不再凭空触发右键', () async {
    final hid = HidService.instance;
    // 等价于 touchpad._abortActiveInput() 的防御性释放
    await hid.releaseHeldButtons();
    expect(sent, isEmpty);

    // 孤立的 right-up 会被 Windows 应用当成右键点击
    await hid.button('right', false);
    expect(sent, isEmpty, reason: '未按下过的右键不能发 right-up');

    await hid.button('left', false);
    await hid.button('middle', false);
    expect(sent, isEmpty);
  });

  test('真正按住的键可以正常释放，且只发一次抬起', () async {
    final hid = HidService.instance;
    await hid.button('right', true);
    expect(sent, equals(['right:down']));

    await hid.releaseHeldButtons();
    expect(
      sent,
      equals(['right:down', 'right:up']),
      reason: '只释放按住的 right，不碰 left/middle',
    );

    sent.clear();
    await hid.releaseHeldButtons();
    expect(sent, isEmpty, reason: '重复释放不应再发事件');
  });

  test('click 仍是完整的 down → up', () async {
    final hid = HidService.instance;
    await hid.click('left');
    expect(sent, equals(['left:down', 'left:up']));
  });
}

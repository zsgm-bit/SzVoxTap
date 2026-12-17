import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:szvoxtap_app/services/input_mode.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  // 控制器选择飞鼠会订阅陀螺仪；测试里把 sensors 原生方法置空，避免插件缺失异常。
  TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
      .setMockMethodCallHandler(
    const MethodChannel('dev.fluttercommunity.plus/sensors/method'),
    (call) async => null,
  );
  final controller = InputModeController.instance;

  /// 清除冷却，保证用例之间互不干扰。
  void reset() {
    controller.lastResumeAt =
        DateTime.now().subtract(InputModeController.resumeCooldown);
    if (controller.pointerPaused) {
      expect(controller.resumePointer(), isTrue);
    }
    controller.select(InputMode.touchpad);
  }

  setUp(reset);

  test('触控与飞鼠硬互斥，off 停掉两种指针输入', () {
    expect(controller.mode, InputMode.touchpad);
    expect(controller.canSendPointer(source: InputMode.touchpad), isTrue);
    expect(controller.canSendPointer(source: InputMode.airmouse), isFalse);

    controller.select(InputMode.airmouse);
    expect(controller.mode, InputMode.airmouse);
    expect(controller.canSendPointer(source: InputMode.airmouse), isTrue);
    expect(controller.canSendPointer(source: InputMode.touchpad), isFalse);

    controller.select(InputMode.touchpad);
    expect(controller.canSendPointer(source: InputMode.touchpad), isTrue);
    expect(controller.canSendPointer(source: InputMode.airmouse), isFalse);

    controller.select(InputMode.off);
    expect(controller.canSendPointer(source: InputMode.touchpad), isFalse);
    expect(controller.canSendPointer(source: InputMode.airmouse), isFalse);
  });

  test('toggleAirMouse 在飞鼠与触控之间切换', () {
    controller.toggleAirMouse();
    expect(controller.mode, InputMode.airmouse);
    controller.toggleAirMouse();
    expect(controller.mode, InputMode.touchpad);
  });

  test('暂停指针；恢复有 10 秒冷却，冷却中返回 false', () {
    controller.pausePointer('弱网');
    expect(controller.pointerPaused, isTrue);
    expect(controller.weakReason, '弱网');
    expect(controller.resumePointer(), isFalse);
    expect(controller.cooldownRemaining, greaterThan(Duration.zero));
    expect(controller.canSendPointer(source: InputMode.touchpad), isFalse);

    controller.lastResumeAt =
        DateTime.now().subtract(InputModeController.resumeCooldown);
    expect(controller.resumePointer(), isTrue);
    expect(controller.pointerPaused, isFalse);
    expect(controller.weakReason, isNull);
    expect(controller.canSendPointer(source: InputMode.touchpad), isTrue);
  });

  test('重复 pausePointer 不刷新冷却起点，且暂停时两种模式都发不出指针', () {
    controller.select(InputMode.airmouse);
    controller.pausePointer('弱网');
    final at = controller.lastResumeAt;
    controller.pausePointer('链路断开');
    expect(controller.lastResumeAt, at);
    expect(controller.weakReason, '链路断开');
    expect(controller.canSendPointer(source: InputMode.airmouse), isFalse);
    expect(controller.canSendPointer(source: InputMode.touchpad), isFalse);
  });
}

import 'package:fake_async/fake_async.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:szvoxtap_app/services/ime_auto_send.dart';

void main() {
  test('纯逻辑：计算新增后缀', () {
    expect(ImeAutoSendGate.pendingSuffix('', '你好'), '你好');
    expect(ImeAutoSendGate.pendingSuffix('你好', '你好世界'), '世界');
    expect(ImeAutoSendGate.pendingSuffix('你好', '你好'), isNull);
    // 旧文字被改写 → 冲突
    expect(ImeAutoSendGate.pendingSuffix('你好', '你'), isNull);
    expect(ImeAutoSendGate.pendingSuffix('你好世界', '你好地球'), isNull);
  });

  test('判稳：未到延迟不发送，到点才发送一次', () {
    fakeAsync((async) {
      final sent = <String>[];
      final gate = ImeAutoSendGate(
        autoSend: true,
        delayMs: 700,
        onReady: sent.add,
      );

      gate.observe('你');
      async.elapse(const Duration(milliseconds: 300));
      gate.observe('你好');
      async.elapse(const Duration(milliseconds: 300));
      gate.observe('你好世界');

      // 每次变化都重置计时器，中间不应发送
      async.elapse(const Duration(milliseconds: 699));
      expect(sent, isEmpty);

      async.elapse(const Duration(milliseconds: 1));
      expect(sent, ['你好世界']);

      gate.dispose();
    });
  });

  test('前缀保护：发送后只发新增后缀，不重复发整段', () {
    fakeAsync((async) {
      final sent = <String>[];
      final gate = ImeAutoSendGate(
        autoSend: true,
        delayMs: 700,
        onReady: sent.add,
      );

      gate.observe('第一句');
      async.elapse(const Duration(milliseconds: 700));
      expect(sent, ['第一句']);
      gate.markSent(); // 电脑端确认收到
      expect(gate.sentPrefix, '第一句');

      gate.observe('第一句第二句');
      async.elapse(const Duration(milliseconds: 700));
      expect(sent, ['第一句', '第二句']); // 只发新增，不重复"第一句"

      gate.dispose();
    });
  });

  test('冲突：旧文字被改写时暂停自动发送', () {
    fakeAsync((async) {
      final sent = <String>[];
      final gate = ImeAutoSendGate(
        autoSend: true,
        delayMs: 700,
        onReady: sent.add,
      );

      gate.observe('你好');
      async.elapse(const Duration(milliseconds: 700));
      gate.markSent();

      // 用户把"你好"改成了"您好"，已发送前缀被破坏
      gate.observe('您好');
      expect(gate.conflicting, isTrue);
      async.elapse(const Duration(milliseconds: 2000));
      expect(sent, ['你好']); // 没有新增发送

      gate.dispose();
    });
  });

  test('开关关闭：完全不自动发送', () {
    fakeAsync((async) {
      final sent = <String>[];
      final gate = ImeAutoSendGate(
        autoSend: false,
        delayMs: 700,
        onReady: sent.add,
      );

      gate.observe('你好世界');
      async.elapse(const Duration(milliseconds: 3000));
      expect(sent, isEmpty);

      // 运行中打开开关后恢复
      gate.setAutoSend(true);
      gate.observe('你好世界');
      async.elapse(const Duration(milliseconds: 700));
      expect(sent, ['你好世界']);

      gate.dispose();
    });
  });

  test('运行中关闭开关：取消已排队发送', () {
    fakeAsync((async) {
      final sent = <String>[];
      final gate = ImeAutoSendGate(
        autoSend: true,
        delayMs: 700,
        onReady: sent.add,
      );

      gate.observe('你好');
      async.elapse(const Duration(milliseconds: 300));
      gate.setAutoSend(false); // 设置页关掉开关
      async.elapse(const Duration(milliseconds: 2000));
      expect(sent, isEmpty); // 已排队的定时器被取消

      gate.dispose();
    });
  });

  test('判稳延迟调整：运行时改延迟立即生效', () {
    fakeAsync((async) {
      final sent = <String>[];
      final gate = ImeAutoSendGate(
        autoSend: true,
        delayMs: 700,
        onReady: sent.add,
      );

      gate.observe('你好');
      gate.setDelayMs(200); // 设置页拖动滑块
      async.elapse(const Duration(milliseconds: 199));
      expect(sent, isEmpty);
      async.elapse(const Duration(milliseconds: 1));
      expect(sent, ['你好']);

      gate.dispose();
    });
  });

  test('reset：清空后从头开始', () {
    fakeAsync((async) {
      final sent = <String>[];
      final gate = ImeAutoSendGate(
        autoSend: true,
        delayMs: 700,
        onReady: sent.add,
      );

      gate.observe('旧内容');
      async.elapse(const Duration(milliseconds: 700));
      gate.markSent();

      gate.reset();
      expect(gate.sentPrefix, '');
      gate.observe('全新内容');
      async.elapse(const Duration(milliseconds: 700));
      expect(sent, ['旧内容', '全新内容']);

      gate.dispose();
    });
  });

  test('成功后清空输入框：先 observe(\'\') 再 reset，下一句从空框开始', () {
    fakeAsync((async) {
      final sent = <String>[];
      final gate = ImeAutoSendGate(
        autoSend: true,
        delayMs: 700,
        onReady: sent.add,
      );

      gate.observe('第一句');
      async.elapse(const Duration(milliseconds: 700));
      expect(sent, ['第一句']);
      gate.markSent();

      // 模拟 _onAutoSend 成功分支：_controller.clear() 触发 observe('')，随后 reset()
      gate.observe('');
      gate.reset();
      expect(gate.conflicting, isFalse);
      expect(gate.sentPrefix, '');

      // 下一句不会带着旧文字，也不会因为清空触发误发
      async.elapse(const Duration(milliseconds: 2000));
      expect(sent, ['第一句']);

      gate.observe('第二句');
      async.elapse(const Duration(milliseconds: 700));
      expect(sent, ['第一句', '第二句']);

      gate.dispose();
    });
  });
}

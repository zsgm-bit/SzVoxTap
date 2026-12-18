import 'dart:math' as math;
import 'dart:ui' show Offset, Size;

import 'package:flutter_test/flutter_test.dart';
import 'package:szvoxtap_app/services/touchpad_gesture.dart';

/// 触控板手势引擎纯逻辑单测（不依赖 Widget / 原生通道）。
/// 真机效果仍需在 Android 设备上验收。
class _FakeSink implements TouchpadGestureSink {
  final List<Offset> moves = <Offset>[];
  final List<Offset> scrolls = <Offset>[];
  final List<List<Object>> buttons = <List<Object>>[];
  final List<String> clicks = <String>[];
  final List<String> gestures = <String>[];
  final List<String> voices = <String>[];
  int haptics = 0;

  @override
  void moveBy(double dx, double dy) => moves.add(Offset(dx, dy));

  @override
  void scrollBy(double dx, double dy) => scrolls.add(Offset(dx, dy));

  @override
  void button(String name, bool down) => buttons.add([name, down]);

  @override
  void click(String action) => clicks.add(action);

  @override
  void gesture(String action) => gestures.add(action);

  @override
  void voice(String action) => voices.add(action);

  @override
  void haptic() => haptics++;
}

void main() {
  late _FakeSink sink;
  late TouchpadGestureEngine engine;

  setUp(() {
    sink = _FakeSink();
    engine = TouchpadGestureEngine(sink: sink);
    engine.setCanvas(const Size(300, 400));
  });

  double sumDx(List<Offset> v) => v.fold(0.0, (a, b) => a + b.dx);
  double sumDy(List<Offset> v) => v.fold(0.0, (a, b) => a + b.dy);

  test('单指轻点 = 左键 + 触感反馈', () {
    expect(engine.onDown(1, const Offset(100, 100)), isTrue);
    expect(engine.onUp(1), isTrue);
    expect(sink.clicks, ['left']);
    expect(sink.haptics, 1);
    expect(sink.moves, isEmpty);
  });

  test('单指移动 = 光标增量，不产生点击', () {
    engine.onDown(1, const Offset(100, 100));
    engine.onMove(1, const Offset(104, 103));
    engine.onMove(1, const Offset(110, 106));
    engine.onUp(1);
    expect(sink.moves, [const Offset(4, 3), const Offset(6, 3)]);
    expect(sink.clicks, isEmpty);
  });

  test('长按阈值默认 ≥1 秒；单指一旦移动（拖拽选中）就取消长按动作', () async {
    expect(TouchpadGestureConfig().longPressMs, greaterThanOrEqualTo(1000),
        reason: 'Android/iOS 触屏 500ms 标准会与触控板拖拽选中冲突');
    final e = TouchpadGestureEngine(
      sink: sink,
      config: const TouchpadGestureConfig(longPressMs: 20),
    );
    e.onDown(1, const Offset(100, 100));
    e.onMove(1, const Offset(120, 100)); // 超过静止容差，等同于开始拖选
    await Future<void>.delayed(const Duration(milliseconds: 60));
    expect(sink.gestures, isEmpty);
    expect(sink.clicks, isEmpty);
    e.onUp(1);
  });

  test('单指长按默认触发查词（不再发右键），可自定义为右键/中键', () async {
    final e = TouchpadGestureEngine(
      sink: sink,
      config: const TouchpadGestureConfig(longPressMs: 20),
    );
    e.onDown(1, const Offset(100, 100));
    await Future<void>.delayed(const Duration(milliseconds: 60));
    expect(sink.gestures, ['lookup']);
    expect(sink.clicks, isEmpty);
    e.onUp(1);
    expect(sink.gestures, ['lookup']);
    expect(sink.clicks, isEmpty);

    final sink2 = _FakeSink();
    final e2 = TouchpadGestureEngine(
      sink: sink2,
      config: const TouchpadGestureConfig(
        longPressMs: 20,
        longPressAction: 'right',
      ),
    );
    e2.onDown(1, const Offset(100, 100));
    await Future<void>.delayed(const Duration(milliseconds: 60));
    expect(sink2.clicks, ['right']);
    e2.onUp(1);
    expect(sink2.clicks, ['right']);
  });

  test('单指移动（含停顿后继续移动）只移动光标，绝不触发左键拖选', () async {
    engine.onDown(1, const Offset(100, 100));
    await Future<void>.delayed(const Duration(milliseconds: 200));
    engine.onMove(1, const Offset(112, 100));
    // 中途停顿（可能超过旧 170ms 隐式拖选阈值）后继续移动
    await Future<void>.delayed(const Duration(milliseconds: 200));
    engine.onMove(1, const Offset(140, 100));
    await Future<void>.delayed(const Duration(milliseconds: 200));
    engine.onMove(1, const Offset(160, 100));
    expect(sink.buttons, isEmpty);
    engine.onUp(1);
    expect(sink.buttons, isEmpty);
    expect(sink.clicks, isEmpty);
    expect(sumDx(sink.moves), closeTo(60, 0.001));
  });

  test('双击后按住拖动 = 左键按下 + 拖动 + 抬起', () {
    engine.onDown(1, const Offset(100, 100));
    engine.onUp(1);
    engine.onDown(1, const Offset(101, 100));
    engine.onMove(1, const Offset(108, 100));
    engine.onMove(1, const Offset(118, 100));
    engine.onUp(1);
    expect(sink.clicks, ['left']);
    expect(sink.buttons, [
      ['left', true],
      ['left', false],
    ]);
    expect(sumDx(sink.moves), closeTo(17, 0.001));
  });

  test('两次轻点 = 两次左键（系统双击）', () {
    engine.onDown(1, const Offset(100, 100));
    engine.onUp(1);
    engine.onDown(1, const Offset(101, 101));
    engine.onUp(1);
    expect(sink.clicks, ['left', 'left']);
  });

  test('双指轻点 = 右键（默认）', () {
    engine.onDown(1, const Offset(100, 100));
    engine.onDown(2, const Offset(140, 100));
    engine.onUp(1);
    engine.onUp(2);
    expect(sink.clicks, ['right']);
  });

  test('双指轻点配置为 off 时不发按键', () {
    engine.config = const TouchpadGestureConfig(twoFingerClick: 'off');
    engine.onDown(1, const Offset(100, 100));
    engine.onDown(2, const Offset(140, 100));
    engine.onUp(1);
    engine.onUp(2);
    expect(sink.clicks, isEmpty);
  });

  test('双指上下/左右滑动 = 横竖滚动，受滚动速度影响', () {
    engine.config = const TouchpadGestureConfig(scrollSpeed: 1.5);
    engine.onDown(1, const Offset(100, 100));
    engine.onDown(2, const Offset(140, 100));
    engine.onMove(1, const Offset(100, 120));
    engine.onMove(2, const Offset(140, 120));
    engine.onUp(1);
    engine.onUp(2);
    expect(sink.scrolls, isNotEmpty);
    expect(sumDx(sink.scrolls), closeTo(0, 0.001));
    expect(sumDy(sink.scrolls), closeTo(30, 0.001));

    sink.scrolls.clear();
    engine.onDown(1, const Offset(100, 100));
    engine.onDown(2, const Offset(140, 100));
    engine.onMove(1, const Offset(120, 100));
    engine.onMove(2, const Offset(160, 100));
    engine.onUp(1);
    engine.onUp(2);
    expect(sumDx(sink.scrolls), closeTo(30, 0.001));
    expect(sumDy(sink.scrolls), closeTo(0, 0.001));
  });

  test('双指张开/捏合 = zoom_in / zoom_out（连续确认后才触发）', () {
    engine.onDown(1, const Offset(100, 100));
    engine.onDown(2, const Offset(200, 100));
    // 单帧内两根手指依次到达，中间态不触发；第二根手指到位才确认
    engine.onMove(2, const Offset(230, 100));
    expect(sink.gestures, isEmpty);
    engine.onMove(2, const Offset(240, 100));
    expect(sink.gestures, ['zoom_in']);
    engine.onMove(2, const Offset(150, 100));
    expect(sink.gestures, ['zoom_in']);
    engine.onMove(2, const Offset(140, 100));
    expect(sink.gestures, ['zoom_in', 'zoom_out']);
  });

  test('双指平移（单指先动产生的中间态）不误触发缩放/旋转', () {
    engine.config = const TouchpadGestureConfig(scrollSpeed: 1.0);
    engine.onDown(1, const Offset(100, 100));
    engine.onDown(2, const Offset(140, 100));
    // 两指平行下移 20px：若按单条事件判几何，会先误判成捏合/旋转
    engine.onMove(1, const Offset(100, 120));
    engine.onMove(2, const Offset(140, 120));
    expect(sink.gestures, isEmpty);
    expect(sumDy(sink.scrolls), closeTo(20, 0.001));
    expect(sumDx(sink.scrolls), closeTo(0, 0.001));
  });

  test('缩放开关关闭时不触发 zoom', () {
    engine.config = const TouchpadGestureConfig(pinchZoom: false);
    engine.onDown(1, const Offset(100, 100));
    engine.onDown(2, const Offset(200, 100));
    engine.onMove(2, const Offset(260, 100));
    expect(sink.gestures, isEmpty);
  });

  test('双指旋转 = rotate_right / rotate_left', () {
    engine.config = const TouchpadGestureConfig(pinchZoom: false);
    // 圆心 (150,200)，半径 80，从 0 开始每次旋转 0.1 rad
    Offset p0(double a) => Offset(150 + 80 * math.cos(a), 200 + 80 * math.sin(a));
    Offset p1(double a) =>
        Offset(150 + 80 * math.cos(a + math.pi), 200 + 80 * math.sin(a + math.pi));
    engine.onDown(1, p0(0));
    engine.onDown(2, p1(0));
    for (var i = 1; i <= 5; i++) {
      engine.onMove(1, p0(i * 0.1));
      engine.onMove(2, p1(i * 0.1));
    }
    expect(sink.gestures, contains('rotate_right'));

    sink.gestures.clear();
    engine.onUp(1);
    engine.onUp(2);
    engine.onDown(1, p0(0));
    engine.onDown(2, p1(0));
    for (var i = 1; i <= 5; i++) {
      engine.onMove(1, p0(-i * 0.1));
      engine.onMove(2, p1(-i * 0.1));
    }
    expect(sink.gestures, contains('rotate_left'));
  });

  test('三指移动 = 三指拖移（打开三指拖移开关时）', () {
    engine.config = const TouchpadGestureConfig(threeFingerDrag: true);
    engine.onDown(1, const Offset(100, 100));
    engine.onDown(2, const Offset(140, 100));
    engine.onDown(3, const Offset(180, 100));
    for (var i = 0; i < 4; i++) {
      engine.onMove(1, Offset(100 + (i + 1) * 8.0, 100));
      engine.onMove(2, Offset(140 + (i + 1) * 8.0, 100));
      engine.onMove(3, Offset(180 + (i + 1) * 8.0, 100));
    }
    engine.onUp(1);
    engine.onUp(2);
    engine.onUp(3);
    expect(sink.buttons.first, ['left', true]);
    expect(sink.buttons.last, ['left', false]);
    // 确认拖移时已越过的 8/3 px 质心位移不回放，其余都发出
    expect(sumDx(sink.moves), closeTo(32 - 8 / 3, 0.01));
    expect(sink.clicks, isEmpty);
  });

  test('三指拖移开关关闭时不拖动', () {
    engine.config = const TouchpadGestureConfig(threeFingerDrag: false);
    engine.onDown(1, const Offset(100, 100));
    engine.onDown(2, const Offset(140, 100));
    engine.onDown(3, const Offset(180, 100));
    engine.onMove(1, const Offset(120, 100));
    engine.onMove(2, const Offset(160, 100));
    engine.onMove(3, const Offset(200, 100));
    expect(sink.buttons, isEmpty);
    expect(sink.moves, isEmpty);
  });

  test('三指上滑/下滑默认音量加减，左右滑不触发音量', () {
    void swipe(double dx, double dy, List<String> expected) {
      final s = _FakeSink();
      final e = TouchpadGestureEngine(sink: s);
      e.setCanvas(const Size(300, 400));
      final base = const [
        Offset(100, 200),
        Offset(140, 200),
        Offset(180, 200),
      ];
      for (var i = 0; i < 3; i++) {
        e.onDown(i + 1, base[i]);
      }
      for (var step = 1; step <= 3; step++) {
        for (var i = 0; i < 3; i++) {
          e.onMove(i + 1, Offset(base[i].dx + dx * step / 3,
              base[i].dy + dy * step / 3));
        }
      }
      expect(s.gestures, expected);
      expect(s.buttons, isEmpty);
      expect(s.moves, isEmpty);
      for (var i = 0; i < 3; i++) {
        e.onUp(i + 1);
      }
    }

    swipe(0, -60, ['volumeup']);
    swipe(0, 60, ['volumedown']);
    swipe(-60, 0, <String>[]);
    swipe(60, 0, <String>[]);
  });

  test('三指轻点默认中键；可配置为 off / lookup', () {
    expect(const TouchpadGestureConfig().threeFingerClick, 'middle');
    engine.onDown(1, const Offset(100, 100));
    engine.onDown(2, const Offset(140, 100));
    engine.onDown(3, const Offset(180, 100));
    engine.onUp(1);
    engine.onUp(2);
    engine.onUp(3);
    expect(sink.clicks, ['middle']);
    expect(sink.gestures, isEmpty);
  });

  test('三指轻点配置 lookup / middle', () {
    engine.config = const TouchpadGestureConfig(threeFingerClick: 'lookup');
    engine.onDown(1, const Offset(100, 100));
    engine.onDown(2, const Offset(140, 100));
    engine.onDown(3, const Offset(180, 100));
    engine.onUp(1);
    engine.onUp(2);
    engine.onUp(3);
    expect(sink.gestures, ['lookup']);

    sink.clicks.clear();
    engine.config = const TouchpadGestureConfig(threeFingerClick: 'middle');
    engine.onDown(1, const Offset(100, 100));
    engine.onDown(2, const Offset(140, 100));
    engine.onDown(3, const Offset(180, 100));
    engine.onUp(1);
    engine.onUp(2);
    engine.onUp(3);
    expect(sink.clicks, ['middle']);
  });

  test('四指左右默认切换桌面、下滑默认显示桌面、上滑默认关闭', () {
    void swipe(double dx, double dy, List<String> expected) {
      final s = _FakeSink();
      final e = TouchpadGestureEngine(sink: s);
      e.setCanvas(const Size(300, 400));
      final base = [
        const Offset(100, 150),
        const Offset(140, 150),
        const Offset(180, 150),
        const Offset(220, 150),
      ];
      for (var i = 0; i < 4; i++) {
        e.onDown(i + 1, base[i]);
      }
      for (var step = 1; step <= 4; step++) {
        for (var i = 0; i < 4; i++) {
          e.onMove(i + 1, Offset(base[i].dx + dx * step / 4,
              base[i].dy + dy * step / 4));
        }
      }
      expect(s.gestures, expected);
      for (var i = 0; i < 4; i++) {
        e.onUp(i + 1);
      }
    }

    swipe(0, -80, <String>[]);
    swipe(0, 80, ['show_desktop']);
    swipe(80, 0, ['space_right']);
    swipe(-80, 0, ['space_left']);
  });

  test('四指各方向动作可自定义（含语音开关）', () {
    void swipe(double dx, double dy, void Function(_FakeSink) check,
        TouchpadGestureConfig cfg) {
      final s = _FakeSink();
      final e = TouchpadGestureEngine(sink: s, config: cfg);
      e.setCanvas(const Size(300, 400));
      final base = [
        const Offset(100, 150),
        const Offset(140, 150),
        const Offset(180, 150),
        const Offset(220, 150),
      ];
      for (var i = 0; i < 4; i++) {
        e.onDown(i + 1, base[i]);
      }
      for (var step = 1; step <= 4; step++) {
        for (var i = 0; i < 4; i++) {
          e.onMove(i + 1, Offset(base[i].dx + dx * step / 4,
              base[i].dy + dy * step / 4));
        }
      }
      check(s);
      for (var i = 0; i < 4; i++) {
        e.onUp(i + 1);
      }
    }

    const cfg = TouchpadGestureConfig(
      fourFingerLeft: 'voice',
      fourFingerRight: 'off',
      fourFingerUp: 'mission_control',
      fourFingerDown: 'show_desktop',
    );
    swipe(-80, 0, (s) => expect(s.voices, ['voice']), cfg);
    swipe(80, 0, (s) => expect(s.gestures, isEmpty), cfg);
    swipe(0, -80, (s) => expect(s.gestures, ['mission_control']), cfg);
    swipe(0, 80, (s) => expect(s.gestures, ['show_desktop']), cfg);
  });

  test('多指手势总开关关闭时不触发四指', () {
    engine.config = const TouchpadGestureConfig(multiFingerGestures: false);
    engine.onDown(1, const Offset(100, 150));
    engine.onDown(2, const Offset(140, 150));
    engine.onDown(3, const Offset(180, 150));
    engine.onDown(4, const Offset(220, 150));
    for (var step = 1; step <= 4; step++) {
      engine.onMove(1, Offset(100, 150 - step * 20.0));
      engine.onMove(2, Offset(140, 150 - step * 20.0));
      engine.onMove(3, Offset(180, 150 - step * 20.0));
      engine.onMove(4, Offset(220, 150 - step * 20.0));
    }
    expect(sink.gestures, isEmpty);
  });

  test('五指捏合 = launchpad；五指张开 = show_desktop', () {
    List<Offset> ring(double radius) {
      const cx = 150.0, cy = 200.0;
      return List.generate(
        5,
        (i) => Offset(
          cx + radius * math.cos(i * 2 * math.pi / 5),
          cy + radius * math.sin(i * 2 * math.pi / 5),
        ),
      );
    }

    engine.onDown(1, ring(100)[0]);
    engine.onDown(2, ring(100)[1]);
    engine.onDown(3, ring(100)[2]);
    engine.onDown(4, ring(100)[3]);
    engine.onDown(5, ring(100)[4]);
    final inner = ring(70);
    for (var i = 0; i < 5; i++) {
      engine.onMove(i + 1, inner[i]);
    }
    expect(sink.gestures, ['launchpad']);
    for (var i = 0; i < 5; i++) {
      engine.onUp(i + 1);
    }

    final s2 = _FakeSink();
    final e2 = TouchpadGestureEngine(sink: s2);
    e2.setCanvas(const Size(300, 400));
    final outer = ring(100);
    final spread = ring(130);
    for (var i = 0; i < 5; i++) {
      e2.onDown(i + 1, outer[i]);
    }
    for (var i = 0; i < 5; i++) {
      e2.onMove(i + 1, spread[i]);
    }
    expect(s2.gestures, ['show_desktop']);
  });

  test('五指轻点 = 语音开关（越过双击窗口后触发）', () async {
    void fiveTap(Offset center) {
      const r = 30.0;
      for (var i = 0; i < 5; i++) {
        final a = i * 2 * math.pi / 5;
        engine.onDown(i + 1,
            Offset(center.dx + r * math.cos(a), center.dy + r * math.sin(a)));
      }
      for (var i = 0; i < 5; i++) {
        engine.onUp(i + 1);
      }
    }

    fiveTap(const Offset(150, 200));
    // 双击窗口内尚未触发
    expect(sink.voices, isEmpty);
    await Future<void>.delayed(const Duration(milliseconds: 350));
    expect(sink.voices, ['voice']);
    expect(sink.gestures, isEmpty);
  });

  test('五指双击 = 语音常开，不先触发单击语音', () async {
    void fiveTap(Offset center) {
      const r = 30.0;
      for (var i = 0; i < 5; i++) {
        final a = i * 2 * math.pi / 5;
        engine.onDown(i + 1,
            Offset(center.dx + r * math.cos(a), center.dy + r * math.sin(a)));
      }
      for (var i = 0; i < 5; i++) {
        engine.onUp(i + 1);
      }
    }

    fiveTap(const Offset(150, 200));
    fiveTap(const Offset(154, 202));
    await Future<void>.delayed(const Duration(milliseconds: 350));
    expect(sink.voices, ['voice_always_on']);
    expect(sink.voices.contains('voice'), isFalse);
  });

  test('五指轻点/双击/捏合/张开动作可自定义', () async {
    final s = _FakeSink();
    final e = TouchpadGestureEngine(
      sink: s,
      config: const TouchpadGestureConfig(
        fiveFingerTap: 'off',
        fiveFingerDoubleTap: 'lookup',
        fiveFingerPinch: 'mission_control',
        fiveFingerSpread: 'show_desktop',
      ),
    );
    e.setCanvas(const Size(300, 400));
    List<Offset> ring(double radius) {
      const cx = 150.0, cy = 200.0;
      return List.generate(
        5,
        (i) => Offset(
          cx + radius * math.cos(i * 2 * math.pi / 5),
          cy + radius * math.sin(i * 2 * math.pi / 5),
        ),
      );
    }

    // 五指轻点配置 off：无动作
    final r30 = ring(30);
    for (var i = 0; i < 5; i++) {
      e.onDown(i + 1, r30[i]);
    }
    for (var i = 0; i < 5; i++) {
      e.onUp(i + 1);
    }
    await Future<void>.delayed(const Duration(milliseconds: 350));
    expect(s.voices, isEmpty);
    expect(s.gestures, isEmpty);

    // 五指捏合
    final outer = ring(100);
    final inner = ring(70);
    for (var i = 0; i < 5; i++) {
      e.onDown(i + 11, outer[i]);
    }
    for (var i = 0; i < 5; i++) {
      e.onMove(i + 11, inner[i]);
    }
    expect(s.gestures, ['mission_control']);
    for (var i = 0; i < 5; i++) {
      e.onUp(i + 11);
    }

    // 五指张开
    s.gestures.clear();
    final spread = ring(135);
    for (var i = 0; i < 5; i++) {
      e.onDown(i + 21, outer[i]);
    }
    for (var i = 0; i < 5; i++) {
      e.onMove(i + 21, spread[i]);
    }
    expect(s.gestures, ['show_desktop']);
    for (var i = 0; i < 5; i++) {
      e.onUp(i + 21);
    }
  });

  test('多指手势总开关关闭时不触发五指点按', () async {
    engine.config = const TouchpadGestureConfig(multiFingerGestures: false);
    const r = 30.0;
    const center = Offset(150, 200);
    for (var i = 0; i < 5; i++) {
      final a = i * 2 * math.pi / 5;
      engine.onDown(i + 1,
          Offset(center.dx + r * math.cos(a), center.dy + r * math.sin(a)));
    }
    for (var i = 0; i < 5; i++) {
      engine.onUp(i + 1);
    }
    await Future<void>.delayed(const Duration(milliseconds: 350));
    expect(sink.voices, isEmpty);
  });

  test('cancelAll 释放拖拽左键并丢弃待发的五指点按', () async {
    engine.onDown(1, const Offset(100, 100));
    engine.onUp(1);
    engine.onDown(1, const Offset(100, 100));
    engine.onMove(1, const Offset(110, 100));
    expect(sink.buttons, [
      ['left', true],
    ]);
    engine.cancelAll();
    expect(sink.buttons, [
      ['left', true],
      ['left', false],
    ]);
    expect(engine.isTracking, isFalse);

    // 五指点按已进入双击窗口：cancelAll 后不能再触发语音
    const r = 30.0;
    const center = Offset(150, 200);
    for (var i = 0; i < 5; i++) {
      final a = i * 2 * math.pi / 5;
      engine.onDown(i + 1,
          Offset(center.dx + r * math.cos(a), center.dy + r * math.sin(a)));
    }
    for (var i = 0; i < 5; i++) {
      engine.onUp(i + 1);
    }
    engine.cancelAll();
    await Future<void>.delayed(const Duration(milliseconds: 350));
    expect(sink.voices, isEmpty);
  });

  test('MAC 模式捏合阈值更低、确认更快（WIN 模式同幅度不触发）', () {
    void pinch(TouchpadGestureConfig cfg, _FakeSink sink) {
      final e = TouchpadGestureEngine(sink: sink, config: cfg);
      e.setCanvas(const Size(300, 400));
      e.onDown(1, const Offset(100, 100));
      e.onDown(2, const Offset(200, 100));
      // 第一帧距离 105（+5%），普通模式不足 7% 阈值
      e.onMove(2, const Offset(205, 100));
      // 第二帧距离 106（+6%）：MAC 模式（>4.5%）连续两次确认触发 zoom_in
      e.onMove(2, const Offset(206, 100));
      e.onUp(1);
      e.onUp(2);
    }

    final macSink = _FakeSink();
    pinch(const TouchpadGestureConfig(macMode: true), macSink);
    expect(macSink.gestures, ['zoom_in']);

    final winSink = _FakeSink();
    pinch(const TouchpadGestureConfig(), winSink);
    expect(winSink.gestures, isEmpty);
  });

  test('MAC 模式旋转阈值 0.10rad（WIN 模式同幅度不触发）', () {
    Offset p0(double a) => Offset(150 + 80 * math.cos(a), 200 + 80 * math.sin(a));
    Offset p1(double a) =>
        Offset(150 + 80 * math.cos(a + math.pi), 200 + 80 * math.sin(a + math.pi));

    void rotate(TouchpadGestureConfig cfg, _FakeSink sink) {
      final e = TouchpadGestureEngine(sink: sink, config: cfg);
      e.setCanvas(const Size(300, 400));
      e.onDown(1, p0(0));
      e.onDown(2, p1(0));
      // 三帧各旋转 0.06rad → 累计 0.18rad：MAC (>0.10) 连续两次确认触发；WIN (>0.22) 不触发
      for (var i = 1; i <= 3; i++) {
        e.onMove(1, p0(i * 0.06));
        e.onMove(2, p1(i * 0.06));
      }
      e.onUp(1);
      e.onUp(2);
    }

    final macSink = _FakeSink();
    rotate(
      const TouchpadGestureConfig(macMode: true, pinchZoom: false),
      macSink,
    );
    expect(macSink.gestures, contains('rotate_right'));

    final winSink = _FakeSink();
    rotate(const TouchpadGestureConfig(pinchZoom: false), winSink);
    expect(winSink.gestures, isEmpty);
  });

  test('MAC 模式三指拖移 3px 即确认（WIN 模式需要 4px）', () {
    void drag(TouchpadGestureConfig cfg, _FakeSink sink) {
      final e = TouchpadGestureEngine(sink: sink, config: cfg);
      e.setCanvas(const Size(300, 400));
      e.onDown(1, const Offset(100, 100));
      e.onDown(2, const Offset(140, 100));
      e.onDown(3, const Offset(180, 100));
      // 三根手指各右移 3px：质心累计位移 1+1+1=3px
      for (var i = 1; i <= 3; i++) {
        e.onMove(1, Offset(100 + i.toDouble(), 100));
        e.onMove(2, Offset(140 + i.toDouble(), 100));
        e.onMove(3, Offset(180 + i.toDouble(), 100));
      }
      e.onUp(1);
      e.onUp(2);
      e.onUp(3);
    }

    final macSink = _FakeSink();
    drag(
        const TouchpadGestureConfig(macMode: true, threeFingerDrag: true),
        macSink);
    expect(macSink.buttons.first, ['left', true]);
    expect(macSink.buttons.last, ['left', false]);

    final winSink = _FakeSink();
    drag(const TouchpadGestureConfig(threeFingerDrag: true), winSink);
    expect(winSink.buttons, isEmpty);
  });

  test('MAC 模式四指滑动 44px 触发、WIN 模式同幅度不触发', () {
    void swipe(double dx, TouchpadGestureConfig cfg, _FakeSink sink) {
      final e = TouchpadGestureEngine(sink: sink, config: cfg);
      e.setCanvas(const Size(300, 400));
      final base = [
        const Offset(100, 150),
        const Offset(140, 150),
        const Offset(180, 150),
        const Offset(220, 150),
      ];
      for (var i = 0; i < 4; i++) {
        e.onDown(i + 1, base[i]);
      }
      for (var step = 1; step <= 4; step++) {
        for (var i = 0; i < 4; i++) {
          e.onMove(i + 1, Offset(base[i].dx + dx * step / 4, base[i].dy));
        }
      }
      for (var i = 0; i < 4; i++) {
        e.onUp(i + 1);
      }
    }

    final macSink = _FakeSink();
    swipe(44, const TouchpadGestureConfig(macMode: true), macSink);
    expect(macSink.gestures, ['space_right']);

    final winSink = _FakeSink();
    swipe(44, const TouchpadGestureConfig(), winSink);
    expect(winSink.gestures, isEmpty);
  });

  test('手掌过滤：半径过大的触点被忽略', () {
    expect(engine.onDown(1, const Offset(100, 100), radius: 50), isFalse);
    expect(engine.isTracking, isFalse);
    engine.onMove(1, const Offset(120, 100));
    engine.onUp(1);
    expect(sink.moves, isEmpty);
    expect(sink.clicks, isEmpty);

    engine.config = const TouchpadGestureConfig(palmRejection: false);
    expect(engine.onDown(1, const Offset(100, 100), radius: 50), isTrue);
  });

  test('边缘防误触：画布边缘触点被忽略，可关闭', () {
    expect(engine.onDown(1, const Offset(4, 200)), isFalse);
    expect(engine.onDown(2, const Offset(150, 2)), isFalse);
    expect(engine.onDown(3, const Offset(299, 200)), isFalse);
    expect(engine.isTracking, isFalse);

    engine.config = const TouchpadGestureConfig(edgeFilter: false);
    expect(engine.onDown(4, const Offset(4, 200)), isTrue);
  });

  test('压感重按：仅有效中间压感值触发，1.0 不误触', () {
    engine.config = const TouchpadGestureConfig(
      pressureClick: true,
      longPressMs: 5000,
      longPressAction: 'right',
    );
    engine.onDown(1, const Offset(100, 100), pressure: 0.9);
    expect(sink.clicks, ['right']);
    engine.onUp(1);
    expect(sink.clicks, ['right']);

    sink.clicks.clear();
    engine.onDown(1, const Offset(100, 100), pressure: 1.0);
    expect(sink.clicks, isEmpty, reason: '不支持压感的设备固定上报 1.0，不能误触重按');
    engine.onUp(1);
    expect(sink.clicks, ['left']);

    sink.clicks.clear();
    engine.config = const TouchpadGestureConfig(
      pressureClick: false,
      longPressMs: 5000,
      longPressAction: 'right',
    );
    engine.onDown(1, const Offset(100, 100), pressure: 0.9);
    expect(sink.clicks, isEmpty);
    engine.onUp(1);
    expect(sink.clicks, ['left']);
  });

  test('cancel 会释放已按下的拖拽左键', () {
    engine.onDown(1, const Offset(100, 100));
    engine.onUp(1);
    engine.onDown(1, const Offset(100, 100));
    engine.onMove(1, const Offset(110, 100));
    expect(sink.buttons, [
      ['left', true],
    ]);
    engine.onCancel(1);
    expect(sink.buttons, [
      ['left', true],
      ['left', false],
    ]);
    expect(engine.isTracking, isFalse);
  });

  test('dispose 释放拖拽并清空状态', () {
    engine.config = const TouchpadGestureConfig(threeFingerDrag: true);
    engine.onDown(1, const Offset(100, 100));
    engine.onDown(2, const Offset(140, 100));
    engine.onDown(3, const Offset(180, 100));
    engine.onMove(1, const Offset(110, 100));
    engine.onMove(2, const Offset(150, 100));
    engine.onMove(3, const Offset(190, 100));
    expect(sink.buttons, [
      ['left', true],
    ]);
    engine.dispose();
    expect(sink.buttons, [
      ['left', true],
      ['left', false],
    ]);
    expect(engine.isTracking, isFalse);
  });
}

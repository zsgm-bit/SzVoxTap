import 'dart:async';
import 'dart:math' as math;
import 'dart:ui' show Offset, Size;

/// 触控板手势的纯逻辑引擎：不依赖 Widget，便于单测。
///
/// 手势模型参考项目：
/// - AirMouse（cornradio）https://github.com/cornradio/AirMouse ：手机触控板的单/双/三指手势、
///   三指拖拽与长按拖拽、触控板逻辑模块化
/// - MoteDeck https://github.com/HZDavy/MoteDeck ：按键单击/双击/长按语义映射
/// - VibePad https://github.com/ignatovv/VibePad ：按压/释放触发与死区迟滞的交互设计
///
/// 识别结果全部以「语义」形式交给 [TouchpadGestureSink]：
/// - 移动/滚动是连续增量；
/// - 缩放/旋转/多指手势是语义动作，由电脑端按实际系统翻译，或由 HID 回退发快捷键。
class TouchpadGestureConfig {
  const TouchpadGestureConfig({
    this.twoFingerClick = 'right',
    this.threeFingerClick = 'middle',
    this.longPressAction = 'lookup',
    // ≥1 秒才触发：Android/iOS 触屏长按标准是 500ms，但触控板上「按住拖拽
    // 选中」100~300ms 就起步，500ms 正好落在误判窗口。见 AppSettings.longPressDefaultMs。
    this.longPressMs = 1200,
    this.scrollSpeed = 1.0,
    this.multiFingerGestures = true,
    this.threeFingerDrag = false,
    this.threeFingerUp = 'volumeup',
    this.threeFingerDown = 'volumedown',
    this.pinchZoom = true,
    this.rotateEnabled = true,
    this.edgeFilter = true,
    this.palmRejection = true,
    this.pressureClick = false,
    this.fourFingerLeft = 'space_left',
    this.fourFingerRight = 'space_right',
    this.fourFingerUp = 'off',
    this.fourFingerDown = 'show_desktop',
    this.fiveFingerTap = 'voice',
    this.fiveFingerDoubleTap = 'voice_always_on',
    this.fiveFingerPinch = 'launchpad',
    this.fiveFingerSpread = 'show_desktop',
    this.macMode = false,
  });

  final String twoFingerClick;
  final String threeFingerClick;
  final String longPressAction;
  final int longPressMs;
  final double scrollSpeed;
  final bool multiFingerGestures;
  final bool threeFingerDrag;
  final bool pinchZoom;
  final bool rotateEnabled;
  final bool edgeFilter;
  final bool palmRejection;
  final bool pressureClick;

  /// MAC 全屏模式：更细腻的捏合 / 旋转 / 四指阈值，三指拖移更快确认，接近妙控板手感。
  /// 五指动作保持既有的轻点/双击/捏合/张开行为不变。
  final bool macMode;

  /// 三指上滑 / 下滑动作（默认音量加 / 音量减；三指拖移开启时优先生效）
  final String threeFingerUp;
  final String threeFingerDown;

  /// 四指各方向语义动作（off 表示不触发）
  final String fourFingerLeft;
  final String fourFingerRight;
  final String fourFingerUp;
  final String fourFingerDown;

  /// 五指：轻点、双击、捏合、张开各自的动作（语音动作在手机本地执行）
  final String fiveFingerTap;
  final String fiveFingerDoubleTap;
  final String fiveFingerPinch;
  final String fiveFingerSpread;
}

abstract class TouchpadGestureSink {
  void moveBy(double dx, double dy);

  void scrollBy(double dx, double dy);

  void button(String name, bool down);

  void click(String action);

  void gesture(String action);

  void haptic();

  /// 本地语音动作：voice（普通语音开关）/ voice_always_on（语音常开开关）。
  /// 默认空实现，方便纯逻辑测试只关心需要的方法。
  void voice(String action) {}
}

class TouchpadGestureEngine {
  TouchpadGestureEngine({
    required this.sink,
    TouchpadGestureConfig config = const TouchpadGestureConfig(),
  }) : _config = config;

  final TouchpadGestureSink sink;

  TouchpadGestureConfig _config;
  TouchpadGestureConfig get config => _config;
  set config(TouchpadGestureConfig value) => _config = value;

  static const double _slop = 8.0;
  static const int _tapMs = 320;
  static const int _doubleTapMs = 300;
  static const double _doubleTapPx = 30.0;
  static const int _fiveTapMs = 500;
  static const double _fiveTapSlop = 14.0;
  static const int _fiveDoubleTapMs = 300;
  static const double _fiveDoubleTapPx = 96.0;

  final Map<int, Offset> _pos = <int, Offset>{};
  final Map<int, double> _ptrTravel = <int, double>{};
  final Set<int> _ignored = <int>{};

  Size _canvas = Size.zero;

  Timer? _holdTimer;
  DateTime _downAt = DateTime.now();
  Offset _gestureStart = Offset.zero;
  int _peak = 0;
  double _maxTravel = 0;

  bool _scrolled = false;
  bool _claimed = false;
  bool _dragActive = false;
  bool _threeDragActive = false;
  bool _multiTriggered = false;
  bool _doubleTapCandidate = false;

  DateTime? _lastTapUp;
  Offset? _lastTapPos;

  // 五指轻点/双击：单击动作延迟到双击窗口结束再发，避免双击时先触发语音
  Timer? _fiveTapTimer;
  DateTime? _fiveTapUpAt;
  Offset? _fiveTapCenter;

  Offset? _lastCentroid;
  double? _lastDistance;
  double? _lastAngle;
  double? _pinchBase;
  double _rotAccum = 0;
  double _twoTravel = 0;
  double _threeTravel = 0;
  Offset _threeSwipe = Offset.zero;
  Offset _fourTravel = Offset.zero;
  double? _fiveRadius;

  // Android 会把同一帧里两根手指的移动拆成两条 onMove 依次送达。
  // 若一有距离/角度变化就立刻触发缩放/旋转，双指平移的中间态会被误判成
  // 捏合或旋转。这里要求同一方向连续两次越界才确认，期间滚动量暂存，
  // 确认失败（其实是平移）时再补发，避免滚动丢半截或误触发快捷手势。
  int _pinchPending = 0;
  int _rotPending = 0;
  Offset _pendingScroll = Offset.zero;

  bool get isTracking => _pos.isNotEmpty;
  int get activePointers => _pos.length;

  void setCanvas(Size size) {
    _canvas = size;
  }

  void dispose() {
    cancelAll();
  }

  /// 取消当前所有触点/未完成手势并释放已按下的拖拽键（旋转屏幕、退出全屏时调用）。
  void cancelAll() {
    _cancelHold();
    _fiveTapTimer?.cancel();
    _fiveTapTimer = null;
    _fiveTapUpAt = null;
    _fiveTapCenter = null;
    if (_dragActive || _threeDragActive) {
      sink.button('left', false);
    }
    _dragActive = false;
    _threeDragActive = false;
    _pos.clear();
    _ptrTravel.clear();
    _ignored.clear();
    _lastTapUp = null;
    _lastTapPos = null;
    _clearGesture();
  }

  bool onDown(int id, Offset pos, {double pressure = 0, double radius = 0}) {
    if (_ignored.contains(id)) return false;
    if (_pos.length >= 5) {
      _ignored.add(id);
      return false;
    }
    if (_config.palmRejection && radius > 38.0) {
      _ignored.add(id);
      return false;
    }
    if (_config.edgeFilter && _isEdge(pos)) {
      _ignored.add(id);
      return false;
    }

    if (_pos.isEmpty) _resetForNewGesture();
    _pos[id] = pos;
    _ptrTravel[id] = 0.0;

    if (_pos.length == 1) {
      _peak = 1;
      _gestureStart = pos;
      _doubleTapCandidate = false;
      final lastUp = _lastTapUp;
      final lastPos = _lastTapPos;
      if (lastUp != null &&
          lastPos != null &&
          DateTime.now().difference(lastUp).inMilliseconds <= _doubleTapMs &&
          (pos - lastPos).distance <= _doubleTapPx) {
        _doubleTapCandidate = true;
        _lastTapUp = null;
        _lastTapPos = null;
      } else {
        _startHold();
      }
      _maybePressure(pressure);
    } else {
      _peak = math.max(_peak, _pos.length);
      _cancelHold();
      _doubleTapCandidate = false;
      if (_dragActive) {
        sink.button('left', false);
        _dragActive = false;
      }
      if (_threeDragActive && _pos.length != 3) _endThreeDrag();
    }

    _rebaseline();
    return true;
  }

  bool onMove(int id, Offset pos, {double pressure = 0}) {
    if (_ignored.contains(id)) return false;
    final prev = _pos[id];
    if (prev == null) return false;

    final delta = pos - prev;
    _pos[id] = pos;
    final travel = (_ptrTravel[id] ?? 0.0) + delta.distance;
    _ptrTravel[id] = travel;
    if (travel > _maxTravel) _maxTravel = travel;

    final count = _pos.length;
    if (count == 1) {
      if (_maxTravel > _slop) _cancelHold();
      if (!_dragActive && _doubleTapCandidate && _maxTravel > 4.0) {
        _doubleTapCandidate = false;
        _dragActive = true;
        _claimed = true;
        _cancelHold();
        sink.haptic();
        sink.button('left', true);
      }
      _maybePressure(pressure);
      if (_dragActive) {
        if (delta.dx != 0 || delta.dy != 0) sink.moveBy(delta.dx, delta.dy);
        return true;
      }
      if (_claimed) return true;
      if (delta.dx != 0 || delta.dy != 0) sink.moveBy(delta.dx, delta.dy);
      return true;
    }

    _cancelHold();
    if (count == 2) {
      _moveTwo();
    } else if (count == 3) {
      _moveThree();
    } else if (count == 4) {
      _moveFour();
    } else if (count == 5) {
      _moveFive();
    }
    return true;
  }

  bool onUp(int id) {
    if (_ignored.remove(id)) return false;
    final center = _centroid();
    if (_pos.remove(id) == null) return false;
    _ptrTravel.remove(id);

    if (_dragActive) {
      _dragActive = false;
      sink.button('left', false);
    }
    if (_threeDragActive && _pos.length != 3) _endThreeDrag();

    if (_pos.isNotEmpty) {
      _rebaseline();
      return true;
    }

    _cancelHold();
    final elapsedMs = DateTime.now().difference(_downAt).inMilliseconds;
    final quick = elapsedMs <= _tapMs;
    final still = _maxTravel <= _slop;
    if (!_claimed && !_scrolled) {
      if (_peak == 5 &&
          _config.multiFingerGestures &&
          elapsedMs <= _fiveTapMs &&
          _maxTravel <= _fiveTapSlop) {
        _handleFiveTap(center);
      } else if (quick && still) {
        if (_peak == 1) {
          sink.haptic();
          sink.click('left');
          _lastTapUp = DateTime.now();
          _lastTapPos = _gestureStart;
        } else if (_peak == 2) {
          _fireAction(_config.twoFingerClick);
        } else if (_peak == 3) {
          _fireAction(_config.threeFingerClick);
        }
      }
    }
    _clearGesture();
    return true;
  }

  void _handleFiveTap(Offset center) {
    final now = DateTime.now();
    final lastUp = _fiveTapUpAt;
    final lastCenter = _fiveTapCenter;
    if (_fiveTapTimer != null &&
        lastUp != null &&
        lastCenter != null &&
        now.difference(lastUp).inMilliseconds <= _fiveDoubleTapMs &&
        (center - lastCenter).distance <= _fiveDoubleTapPx) {
      _fiveTapTimer!.cancel();
      _fiveTapTimer = null;
      _fiveTapUpAt = null;
      _fiveTapCenter = null;
      _fireAction(_config.fiveFingerDoubleTap);
      return;
    }
    _fiveTapTimer?.cancel();
    _fiveTapUpAt = now;
    _fiveTapCenter = center;
    _fiveTapTimer = Timer(const Duration(milliseconds: _fiveDoubleTapMs), () {
      _fiveTapTimer = null;
      _fiveTapUpAt = null;
      _fiveTapCenter = null;
      if (_config.fiveFingerTap != 'off') {
        _fireAction(_config.fiveFingerTap);
      }
    });
  }

  bool onCancel(int id) {
    if (_ignored.remove(id)) return false;
    if (_pos.remove(id) == null) return false;
    _ptrTravel.remove(id);
    if (_dragActive) {
      _dragActive = false;
      sink.button('left', false);
    }
    if (_threeDragActive && _pos.length != 3) _endThreeDrag();
    if (_pos.isEmpty) {
      _cancelHold();
      _clearGesture();
    } else {
      _rebaseline();
    }
    return true;
  }

  // ------------------------------------------------------------ 手势实现
  void _moveTwo() {
    final c = _centroid();
    final dist = _distance();
    final ang = _angle();
    final prevC = _lastCentroid ?? c;
    final d = c - prevC;
    _lastCentroid = c;

    var pinchDir = 0;
    final pinchBase = _pinchBase;
    final zoomInRatio = _config.macMode ? 1.045 : 1.07;
    final zoomOutRatio = _config.macMode ? 0.957 : 0.935;
    if (_config.pinchZoom && pinchBase != null && pinchBase > 4 && dist > 4) {
      final ratio = dist / pinchBase;
      if (ratio > zoomInRatio) {
        pinchDir = 1;
      } else if (ratio < zoomOutRatio) {
        pinchDir = -1;
      }
    }
    if (pinchDir == 0) {
      _pinchPending = 0;
    } else if (_pinchPending == pinchDir) {
      sink.gesture(pinchDir > 0 ? 'zoom_in' : 'zoom_out');
      _pinchBase = dist;
      _pinchPending = 0;
      _rotAccum = 0;
      _rotPending = 0;
      _pendingScroll = Offset.zero;
      _scrolled = true;
      _lastDistance = dist;
      _lastAngle = ang;
      return;
    } else {
      _pinchPending = pinchDir;
    }

    if (_config.rotateEnabled) {
      final prevAng = _lastAngle ?? ang;
      _rotAccum += _normAngle(ang - prevAng);
      final rotThreshold = _config.macMode ? 0.10 : 0.22;
      if (_rotAccum.abs() > rotThreshold) {
        final dir = _rotAccum > 0 ? 1 : -1;
        if (_rotPending == dir) {
          sink.gesture(dir > 0 ? 'rotate_right' : 'rotate_left');
          _rotAccum = 0;
          _rotPending = 0;
          _pinchPending = 0;
          _pinchBase = dist;
          _pendingScroll = Offset.zero;
          _scrolled = true;
          _lastDistance = dist;
          _lastAngle = ang;
          return;
        }
        _rotPending = dir;
      } else {
        _rotPending = 0;
      }
    } else {
      _rotAccum = 0;
      _rotPending = 0;
    }

    if (d.dx != 0 || d.dy != 0) {
      _twoTravel += d.distance;
      final step = Offset(
        d.dx * _config.scrollSpeed,
        d.dy * _config.scrollSpeed,
      );
      if (_pinchPending != 0 || _rotPending != 0) {
        _pendingScroll += step;
      } else {
        final emit = _pendingScroll + step;
        _pendingScroll = Offset.zero;
        if (_twoTravel > 2.0 && (emit.dx != 0 || emit.dy != 0)) {
          _scrolled = true;
          sink.scrollBy(emit.dx, emit.dy);
        }
      }
    }
    _lastDistance = dist;
    _lastAngle = ang;
  }

  void _moveThree() {
    final c = _centroid();
    final prev = _lastCentroid ?? c;
    final d = c - prev;
    _lastCentroid = c;
    if (_config.threeFingerDrag) {
      if (!_threeDragActive) {
        _threeTravel += d.distance;
        final activateAt = _config.macMode ? 2.5 : 4.0;
        if (_threeTravel < activateAt) return;
        _threeDragActive = true;
        _claimed = true;
        sink.haptic();
        sink.button('left', true);
      }
      if (d.dx != 0 || d.dy != 0) sink.moveBy(d.dx, d.dy);
      return;
    }
    if (_multiTriggered || _claimed) return;
    _threeSwipe += d;
    final triggerAt = _config.macMode ? 36.0 : 44.0;
    if (_threeSwipe.distance < triggerAt) return;
    if (_threeSwipe.dy.abs() < _threeSwipe.dx.abs()) return;
    final action = _threeSwipe.dy < 0
        ? _config.threeFingerUp
        : _config.threeFingerDown;
    _multiTriggered = true;
    _claimed = true;
    _emitAction(action);
  }

  void _moveFour() {
    final c = _centroid();
    final prev = _lastCentroid ?? c;
    final d = c - prev;
    _lastCentroid = c;
    if (!_config.multiFingerGestures || _multiTriggered) return;

    _fourTravel += d;
    final triggerAt = _config.macMode ? 40.0 : 52.0;
    if (_fourTravel.distance < triggerAt) return;
    final String action;
    if (_fourTravel.dx.abs() >= _fourTravel.dy.abs()) {
      action = _fourTravel.dx > 0
          ? _config.fourFingerRight
          : _config.fourFingerLeft;
    } else {
      action = _fourTravel.dy < 0
          ? _config.fourFingerUp
          : _config.fourFingerDown;
    }
    _multiTriggered = true;
    _claimed = true;
    if (_emitAction(action)) sink.haptic();
  }

  void _moveFive() {
    if (!_config.multiFingerGestures || _multiTriggered) return;
    final radius = _averageRadius();
    final base = _fiveRadius;
    if (base == null || base < 8.0) {
      _fiveRadius = radius;
      return;
    }
    final diff = radius - base;
    final ratio = radius / base;
    // 同时要求比例和绝对半径变化，避免五指点按过程中轻微抖动误触。
    if (diff <= -15.0 && ratio <= 0.82) {
      _multiTriggered = true;
      _claimed = true;
      if (_emitAction(_config.fiveFingerPinch)) sink.haptic();
    } else if (diff >= 15.0 && ratio >= 1.22) {
      _multiTriggered = true;
      _claimed = true;
      if (_emitAction(_config.fiveFingerSpread)) sink.haptic();
    }
  }

  // ------------------------------------------------------------ 辅助
  void _startHold() {
    _cancelHold();
    if (_config.longPressAction == 'off' || _config.longPressMs <= 0) return;
    _holdTimer = Timer(Duration(milliseconds: _config.longPressMs), () {
      // 拖拽/选中优先：只要已进入拖动态或有过明显位移，就彻底放弃长按动作，
      // 不靠「慢速拖拽累积到阈值」碰运气。
      if (_pos.length != 1 ||
          _claimed ||
          _scrolled ||
          _dragActive ||
          _maxTravel > _slop) {
        return;
      }
      _claimed = true;
      _fireAction(_config.longPressAction);
    });
  }

  void _maybePressure(double pressure) {
    if (!_config.pressureClick ||
        _claimed ||
        _pos.length != 1 ||
        _config.longPressAction == 'off') {
      return;
    }
    // 部分设备不支持压感时固定上报 1.0；只在有效中间值时触发，避免误触。
    if (pressure > 0.0 && pressure < 1.0 && pressure >= 0.85) {
      _claimed = true;
      _cancelHold();
      _fireAction(_config.longPressAction);
    }
  }

  void _fireAction(String action) {
    _emitAction(action);
  }

  /// 执行一个映射动作；返回是否真正触发了动作。
  bool _emitAction(String action) {
    final a = action.trim().toLowerCase();
    if (a.isEmpty || a == 'off') return false;
    sink.haptic();
    if (a == 'voice' || a == 'voice_always_on') {
      sink.voice(a);
      return true;
    }
    if (a == 'left' || a == 'right' || a == 'middle') {
      sink.click(a);
      return true;
    }
    // lookup / mission_control / show_desktop / space_left / space_right /
    // volumeup / volumedown / launchpad / zoom_in / zoom_out /
    // rotate_left / rotate_right 等语义动作
    sink.gesture(a);
    return true;
  }

  void _endThreeDrag() {
    _threeDragActive = false;
    sink.button('left', false);
  }

  void _cancelHold() {
    _holdTimer?.cancel();
    _holdTimer = null;
  }

  void _resetForNewGesture() {
    _cancelHold();
    _peak = 0;
    _maxTravel = 0;
    _scrolled = false;
    _claimed = false;
    _dragActive = false;
    _threeDragActive = false;
    _multiTriggered = false;
    _doubleTapCandidate = false;
    _downAt = DateTime.now();
    _twoTravel = 0;
    _threeTravel = 0;
    _threeSwipe = Offset.zero;
    _fourTravel = Offset.zero;
    _fiveRadius = null;
    _pinchBase = null;
    _rotAccum = 0;
    _pinchPending = 0;
    _rotPending = 0;
    _pendingScroll = Offset.zero;
    _ptrTravel.clear();
  }

  void _clearGesture() {
    _cancelHold();
    _peak = 0;
    _maxTravel = 0;
    _scrolled = false;
    _claimed = false;
    _dragActive = false;
    _threeDragActive = false;
    _multiTriggered = false;
    _doubleTapCandidate = false;
    _twoTravel = 0;
    _threeTravel = 0;
    _threeSwipe = Offset.zero;
    _fourTravel = Offset.zero;
    _fiveRadius = null;
    _pinchBase = null;
    _rotAccum = 0;
    _lastCentroid = null;
    _lastDistance = null;
    _lastAngle = null;
    _pinchPending = 0;
    _rotPending = 0;
    _pendingScroll = Offset.zero;
    _ptrTravel.clear();
  }

  void _rebaseline() {
    if (_pos.isEmpty) {
      _lastCentroid = null;
      _lastDistance = null;
      _lastAngle = null;
      return;
    }
    _lastCentroid = _centroid();
    final n = _pos.length;
    if (n == 2) {
      _lastDistance = _distance();
      _lastAngle = _angle();
      _pinchBase ??= _lastDistance;
      _twoTravel = 0;
    } else {
      _lastDistance = null;
      _lastAngle = null;
      _pinchBase = null;
      _rotAccum = 0;
      _pinchPending = 0;
      _rotPending = 0;
      _pendingScroll = Offset.zero;
    }
    if (n == 3) {
      _threeTravel = 0;
      _threeSwipe = Offset.zero;
    }
    if (n == 4) {
      _fourTravel = Offset.zero;
      _multiTriggered = false;
    }
    if (n == 5) {
      _fiveRadius = _averageRadius();
      _multiTriggered = false;
    }
  }

  bool _isEdge(Offset p) {
    if (_canvas.isEmpty) return false;
    const margin = 10.0;
    return p.dx < margin ||
        p.dx > _canvas.width - margin ||
        p.dy < 6 ||
        p.dy > _canvas.height - margin;
  }

  Offset _centroid() {
    if (_pos.isEmpty) return Offset.zero;
    var x = 0.0;
    var y = 0.0;
    for (final p in _pos.values) {
      x += p.dx;
      y += p.dy;
    }
    return Offset(x / _pos.length, y / _pos.length);
  }

  double _distance() {
    if (_pos.length != 2) return 0;
    final pts = _pos.values.toList(growable: false);
    return (pts[0] - pts[1]).distance;
  }

  double _angle() {
    if (_pos.length != 2) return 0;
    final pts = _pos.values.toList(growable: false);
    final d = pts[1] - pts[0];
    return math.atan2(d.dy, d.dx);
  }

  double _averageRadius() {
    if (_pos.isEmpty) return 0;
    final c = _centroid();
    var sum = 0.0;
    for (final p in _pos.values) {
      sum += (p - c).distance;
    }
    return sum / _pos.length;
  }

  double _normAngle(double a) {
    while (a > math.pi) {
      a -= math.pi * 2;
    }
    while (a < -math.pi) {
      a += math.pi * 2;
    }
    return a;
  }
}

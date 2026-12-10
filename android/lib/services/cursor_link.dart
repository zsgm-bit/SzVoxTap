import 'dart:async';
import 'dart:convert';

import 'package:flutter/foundation.dart';

import 'native_bridge.dart';

/// 电脑端光标位置回传（需要 TCP 链路：USB 直连 / 局域网）。
///
/// 纯蓝牙 HID 通道拿不到光标坐标——HID 是单向的，电脑不会把光标位置告回来。
/// 所以这里所有能力都是「有则用、无则退化」：
///
///   - [live] 为 true 时，触控板上会画一个迷你光标点，不用抬头看电脑；
///   - 手机发了位移但电脑端坐标没动 → 判定顶到屏幕边缘，提示并自动重锚定；
///   - [recenter] 让电脑把光标拉回屏幕中心（SetCursorPos）。
class CursorLink extends ChangeNotifier {
  CursorLink._();
  static final CursorLink instance = CursorLink._();

  /// 位置回传超过这个时长没更新就认为失效（毫秒）
  static const _staleMs = 2500;

  /// 一个采样周期内累计发出多少像素才做边缘判定（低于此值可能只是抖动）
  static const _edgeSentPx = 24;

  /// 连续多少个采样周期「发了但没动」才判定卡边（15Hz 下 3 个 ≈ 200ms）
  static const _edgeStuck = 3;

  bool _watching = false;
  bool _supported = false;
  DateTime? _lastAt;

  double _x = 0;
  double _y = 0;
  double _w = 0;
  double _h = 0;

  double _sentX = 0;
  double _sentY = 0;
  int _stuck = 0;
  bool _atEdge = false;

  String? _hint;
  int _hintSeq = 0;
  Timer? _hintTimer;
  Timer? _staleTimer;

  /// 判定卡边时回调（由 AirMouse 注册，用来做一次重锚定）
  VoidCallback? onReanchor;

  bool get watching => _watching;

  /// 电脑端正在回传坐标且数据新鲜
  bool get live {
    final at = _lastAt;
    return _supported &&
        at != null &&
        DateTime.now().difference(at).inMilliseconds < _staleMs;
  }

  /// 是否曾经收到过坐标（用于区分「通道不支持」和「暂时没数据」）
  bool get supported => _supported;

  /// 归一化坐标（0~1），无数据时居中
  double get nx => _w > 0 ? (_x / _w).clamp(0.0, 1.0) : 0.5;
  double get ny => _h > 0 ? (_y / _h).clamp(0.0, 1.0) : 0.5;

  int get px => _x.round();
  int get py => _y.round();
  int get screenW => _w.round();
  int get screenH => _h.round();

  /// 当前是否顶在屏幕边缘
  bool get atEdge => _atEdge;

  /// 一次性提示文案（配合 [hintSeq] 变化触发显示）
  String? get hint => _hint;
  int get hintSeq => _hintSeq;

  // ------------------------------------------------------------ 生命周期
  /// 飞鼠开启时调用：让电脑端以 15Hz 回传光标坐标
  Future<void> startWatch() async {
    if (_watching) return;
    _watching = true;
    _supported = false;
    _lastAt = null;
    _atEdge = false;
    _stuck = 0;
    _sentX = 0;
    _sentY = 0;
    _staleTimer ??= Timer.periodic(const Duration(seconds: 1), (_) {
      // 数据过期后要刷一次 UI，把迷你光标点收起来
      if (_supported && !live) notifyListeners();
    });
    notifyListeners();
    await _send({'cmd': 'cursor', 'watch': 1});
  }

  /// 飞鼠关闭 / 断开连接时调用
  Future<void> stopWatch() async {
    _staleTimer?.cancel();
    _staleTimer = null;
    if (!_watching) {
      reset();
      return;
    }
    _watching = false;
    await _send({'cmd': 'cursor', 'watch': 0});
    reset();
  }

  /// 链路断开：清掉位置状态，避免下次连接时拿旧坐标做边缘判定
  void reset() {
    _supported = false;
    _lastAt = null;
    _atEdge = false;
    _stuck = 0;
    _sentX = 0;
    _sentY = 0;
    notifyListeners();
  }

  // ------------------------------------------------------------ 动作
  /// 让电脑把光标拉回屏幕中心（光标卡边 / 找不到时的兜底）
  Future<bool> recenter() async {
    final ok = await _send({'cmd': 'cursor', 'set': 'center'});
    if (ok) {
      _atEdge = false;
      _stuck = 0;
      _hintIt('已回中');
    }
    return ok;
  }

  /// 主动要一次坐标（重定位前刷新一下锚点位置）
  Future<void> requestOnce() => _send({'cmd': 'cursor', 'get': 1});

  // ------------------------------------------------------------ 数据
  /// 飞鼠每发出一段位移就登记一次，用于「发了但没动」的卡边判定
  void noteSent(int dx, int dy) {
    _sentX += dx;
    _sentY += dy;
  }

  /// 电脑端回传的一帧坐标：`{"cmd":"cursor","x":..,"y":..,"w":..,"h":..}`
  void onCursor(Map<String, dynamic> msg) {
    final x = (msg['x'] as num?)?.toDouble();
    final y = (msg['y'] as num?)?.toDouble();
    if (x == null || y == null) return;
    final w = (msg['w'] as num?)?.toDouble();
    final h = (msg['h'] as num?)?.toDouble();

    final had = _supported && _lastAt != null;
    final movedX = x - _x;
    final movedY = y - _y;
    _x = x;
    _y = y;
    if (w != null && w > 0) _w = w;
    if (h != null && h > 0) _h = h;
    _lastAt = DateTime.now();
    _supported = true;

    // ---- 卡边判定：我们发出了位移，但坐标一个像素都没变 ----
    final sent = _sentX.abs() + _sentY.abs();
    if (had && sent >= _edgeSentPx) {
      if (movedX.abs() + movedY.abs() < 2) {
        _stuck++;
      } else {
        _stuck = 0;
        _atEdge = false;
      }
      if (_stuck >= _edgeStuck && !_atEdge) {
        _atEdge = true;
        _hintIt('已到屏幕边缘，反向转手腕即可脱离');
        // 边缘点重锚定：把当前姿态设为零点，清掉残留速度，
        // 用户反向转手腕时立刻有响应，不会先「空转」一段。
        onReanchor?.call();
      }
    }
    _sentX = 0;
    _sentY = 0;
    notifyListeners();
  }

  // ------------------------------------------------------------ 内部
  Future<bool> _send(Map<String, dynamic> msg) async {
    try {
      return await NativeBridge.instance.ctrlSend(jsonEncode(msg));
    } catch (_) {
      return false;
    }
  }

  void _hintIt(String text) {
    _hint = text;
    _hintSeq++;
    _hintTimer?.cancel();
    _hintTimer = Timer(const Duration(milliseconds: 2200), () {
      _hint = null;
      notifyListeners();
    });
    notifyListeners();
  }

  @override
  void dispose() {
    _hintTimer?.cancel();
    _staleTimer?.cancel();
    super.dispose();
  }
}

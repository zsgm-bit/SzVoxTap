import 'dart:collection';

/// 链路质量等级。纯 Dart 定义，方便单测与传输层共用。
enum LinkQuality { good, weak, severe }

/// RTT / 抖动 / 丢包 / 30 秒重连次数的链路质量追踪器。
///
/// 不依赖 Flutter：样本由传输层的 ping/pong 喂进来，[evaluate] 输出带滞回的
/// 等级。滞回规则：升级需要连续 3 次判定，降级需要连续 5 次判定，
/// 避免弱网边界上 `link.state` 来回抖动、指针频繁暂停/恢复。
class LinkQualityTracker {
  LinkQualityTracker({
    DateTime Function()? now,
    this.rttHistory = 20,
    this.lossWindow = 30,
  }) : _now = now ?? DateTime.now;

  final DateTime Function() _now;
  final int rttHistory;
  final int lossWindow;

  // ---- 方案阈值（毫秒 / 比例 / 次数）----
  double weakRttMs = 120;
  double weakJitterMs = 40;
  double weakLossRate = 0.05; // >5%
  int weakReconnectCount = 2; // 30s 内 >=2 次

  double severeRttMs = 250;
  double severeJitterMs = 80;
  int severeConsecutiveLoss = 3; // 连续丢 >=3 次

  final Queue<double> _rtts = Queue<double>();
  final Queue<bool> _losses = Queue<bool>(); // true=丢包, false=成功
  final List<DateTime> _reconnects = <DateTime>[];

  double _lastRtt = 0;
  double _jitter = 0;
  int _consecutiveLoss = 0;

  LinkQuality _quality = LinkQuality.good;
  LinkQuality? _pending;
  int _streak = 0;

  /// 最新 RTT 样本（毫秒），没有样本时为 null。
  double? get lastRtt => _rtts.isEmpty ? null : _rtts.last;

  /// 抖动（RTT 相邻差值的指数滑动平均，毫秒）；也可由外部直接注入。
  double get jitter => _jitter;

  int get consecutiveLoss => _consecutiveLoss;

  /// 当前窗口的丢包率（0~1）。
  double get lossRate {
    if (_losses.isEmpty) return 0;
    return _losses.where((lost) => lost).length / _losses.length;
  }

  /// 30 秒内的重连次数。
  int get reconnectCount {
    _pruneReconnects();
    return _reconnects.length;
  }

  /// 当前已确认等级（调用 [evaluate] 后更新）。
  LinkQuality get quality => _quality;

  /// 不做滞回的原始判定，主要用于测试阈值。
  LinkQuality get rawQuality => _rawEvaluate();

  /// 喂入一次 ping/pong 的 RTT 样本（毫秒），同时更新抖动。
  void addRttSample(num rttMs) {
    final v = rttMs.toDouble();
    if (v < 0) return;
    if (_rtts.isNotEmpty) {
      final delta = (v - _lastRtt).abs();
      _jitter = _jitter * 0.7 + delta * 0.3;
    }
    _lastRtt = v;
    _rtts.addLast(v);
    while (_rtts.length > rttHistory) {
      _rtts.removeFirst();
    }
    _losses.addLast(false);
    _trimLosses();
    _consecutiveLoss = 0;
  }

  /// 外部已有抖动估计时直接覆盖。
  void addJitterSample(num jitterMs) {
    final v = jitterMs.toDouble();
    if (v >= 0) _jitter = v;
  }

  /// 一次 ping 超时 / 发送失败。
  void noteLoss({int count = 1}) {
    if (count <= 0) return;
    for (var i = 0; i < count; i++) {
      _losses.addLast(true);
      _trimLosses();
    }
    _consecutiveLoss += count;
  }

  /// 链路重连成功时调用（30 秒窗口）。
  void noteReconnect() {
    _reconnects.add(_now());
    _pruneReconnects();
  }

  /// 清空样本。[toGood] 为 true 时跳过降级滞回，直接回到 good。
  void reset({bool toGood = false}) {
    _rtts.clear();
    _losses.clear();
    _reconnects.clear();
    _lastRtt = 0;
    _jitter = 0;
    _consecutiveLoss = 0;
    _pending = null;
    _streak = 0;
    if (toGood) _quality = LinkQuality.good;
  }

  /// 按滞回规则输出等级；传输层在等级变化时通知电脑端。
  LinkQuality evaluate() {
    final raw = _rawEvaluate();
    if (raw == _quality) {
      _pending = null;
      _streak = 0;
      return _quality;
    }
    if (_pending != raw) {
      _pending = raw;
      _streak = 1;
    } else {
      _streak++;
    }
    final needed = _rank(raw) > _rank(_quality) ? 3 : 5;
    if (_streak >= needed) {
      _quality = raw;
      _pending = raw;
      _streak = 0;
    }
    return _quality;
  }

  LinkQuality _rawEvaluate() {
    final rttHigh = lastRtt != null && lastRtt! > weakRttMs;
    final jitterHigh = _jitter > weakJitterMs;
    final lossHigh = lossRate > weakLossRate;
    final reconnectHigh = reconnectCount >= weakReconnectCount;

    if ((lastRtt != null && lastRtt! > severeRttMs) ||
        _jitter > severeJitterMs ||
        _consecutiveLoss >= severeConsecutiveLoss) {
      return LinkQuality.severe;
    }
    // 任意两项越过 weak 阈值即升到 severe。
    final weakHits = [rttHigh, jitterHigh, lossHigh, reconnectHigh]
        .where((hit) => hit)
        .length;
    if (weakHits >= 2) return LinkQuality.severe;
    if (rttHigh || jitterHigh || lossHigh || reconnectHigh) {
      return LinkQuality.weak;
    }
    return LinkQuality.good;
  }

  void _trimLosses() {
    while (_losses.length > lossWindow) {
      _losses.removeFirst();
    }
  }

  void _pruneReconnects() {
    final cutoff = _now().subtract(const Duration(seconds: 30));
    _reconnects.removeWhere((at) => at.isBefore(cutoff));
  }

  static int _rank(LinkQuality q) => switch (q) {
        LinkQuality.good => 0,
        LinkQuality.weak => 1,
        LinkQuality.severe => 2,
      };
}

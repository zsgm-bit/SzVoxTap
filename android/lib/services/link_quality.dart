import 'dart:collection';

/// 链路质量等级。纯 Dart 定义，方便单测与传输层共用。
///
/// `recovering` 是「恢复确认中」内部态：指标已回到正常，但必须连续确认
/// [recoverConfirmPeriods] 个周期且累计保持 [recoverHoldMs] 才允许切回 good。
/// 无论从 weak 还是 severe 恢复，都**必须**经过此态，禁止橙/红直接跳灰——
/// 这是 UI 不闪烁的核心保证（一套状态语言同时服务语音与操控）。
enum LinkQuality { good, weak, severe, recovering }

/// 场景校准阈值。会议/音频 与 串流/远控 各一套，互不共用。
/// 正常上限 ≤100ms（游戏级延迟），一律不判为弱网。
class LinkProfile {
  const LinkProfile({
    required this.name,
    required this.weakRttMs,
    required this.severeRttMs,
    required this.weakJitterMs,
    required this.severeJitterMs,
    required this.weakLossRate,
    required this.recoverLossRate,
    required this.severeConsecutiveLoss,
    required this.pingTimeoutMs,
    required this.weakReconnectCount,
    this.recoverConfirmPeriods = 4,
    this.recoverHoldMs = 5000,
    this.degradePeriods = 2,
  });

  final String name;
  final double weakRttMs;
  final double severeRttMs;
  final double weakJitterMs;
  final double severeJitterMs;
  final double weakLossRate;
  final double recoverLossRate;
  final int severeConsecutiveLoss;
  final double pingTimeoutMs;
  final int weakReconnectCount;
  final int recoverConfirmPeriods;
  final int recoverHoldMs;
  final int degradePeriods;

  /// 会议/语音：宽松，容忍 100ms 级延迟。
  static const LinkProfile meeting = LinkProfile(
    name: 'meeting',
    weakRttMs: 180,
    severeRttMs: 500,
    weakJitterMs: 80,
    severeJitterMs: 160,
    weakLossRate: 0.09,
    recoverLossRate: 0.025,
    severeConsecutiveLoss: 4,
    pingTimeoutMs: 2200,
    weakReconnectCount: 3,
  );

  /// 串流/远控：收紧阈值，指针手感优先。
  static const LinkProfile streaming = LinkProfile(
    name: 'streaming',
    weakRttMs: 120,
    severeRttMs: 300,
    weakJitterMs: 50,
    severeJitterMs: 110,
    weakLossRate: 0.06,
    recoverLossRate: 0.02,
    severeConsecutiveLoss: 3,
    pingTimeoutMs: 2000,
    weakReconnectCount: 3,
  );
}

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
    LinkProfile? profile,
  })  : _now = now ?? DateTime.now,
        profile = profile ?? LinkProfile.meeting;

  final DateTime Function() _now;
  final int rttHistory;
  final int lossWindow;

  /// 场景校准：会议/音频 与 串流/远控 两套阈值，不共用。
  final LinkProfile profile;

  // ---- 阈值代理：全部来自 profile，兼容旧字段名 ----
  // 放宽：100ms 级延迟（打游戏级别）视为正常，不触发弱网降频/暂停。
  double get weakRttMs => profile.weakRttMs;
  double get weakJitterMs => profile.weakJitterMs;
  double get weakLossRate => profile.weakLossRate;
  int get weakReconnectCount => profile.weakReconnectCount;

  double get severeRttMs => profile.severeRttMs;
  double get severeJitterMs => profile.severeJitterMs;
  int get severeConsecutiveLoss => profile.severeConsecutiveLoss;

  final Queue<double> _rtts = Queue<double>();
  final Queue<bool> _losses = Queue<bool>(); // true=丢包, false=成功
  final List<DateTime> _reconnects = <DateTime>[];

  double _lastRtt = 0;
  double _jitter = 0;
  int _consecutiveLoss = 0;

  LinkQuality _quality = LinkQuality.good;
  LinkQuality? _pending;
  int _streak = 0;

  /// 恢复确认锁：进入 recovering 的时刻，以及恢复观察期起点。
  DateTime? _recoveringSince;
  int _recoverStreak = 0;

  /// 降级来源：从哪个降级态进入恢复确认，回弹时退回它（而非跳灰）。
  LinkQuality _recoverFrom = LinkQuality.weak;

  /// 恢复观察进度（0~1），供 Tooltip 显示「4 周期 + 5s」双进度。
  double get recoverProgress {
    if (_quality != LinkQuality.recovering || _recoveringSince == null) return 0;
    final byTime = _now().difference(_recoveringSince!).inMilliseconds /
        profile.recoverHoldMs;
    final byPeriod = _recoverStreak / profile.recoverConfirmPeriods;
    return byTime.clamp(0.0, 1.0) < byPeriod
        ? byTime.clamp(0.0, 1.0)
        : byPeriod.clamp(0.0, 1.0);
  }

  /// 恢复观察进度的可读文本，如 "3/4 · 4.2s/5s"。
  String get recoverProgressText {
    final secs = _recoveringSince == null
        ? 0.0
        : _now().difference(_recoveringSince!).inMilliseconds / 1000.0;
    return '$_recoverStreak/${profile.recoverConfirmPeriods} · '
        '${secs.toStringAsFixed(1)}s/${(profile.recoverHoldMs / 1000).toStringAsFixed(0)}s';
  }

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
    _recoveringSince = null;
    _recoverStreak = 0;
    _recoverFrom = LinkQuality.weak;
    if (toGood) _quality = LinkQuality.good;
  }

  /// 按滞回规则输出等级；传输层在等级变化时通知电脑端。
  LinkQuality evaluate() {
    final raw = _rawEvaluate();

    // 恢复确认中：指标一旦回弹，立刻退回原降级态，重新开始确认。
    if (_quality == LinkQuality.recovering) {
      if (raw != LinkQuality.good) {
        _quality = _recoverFrom;
        _recoveringSince = null;
        _recoverStreak = 0;
        _pending = raw;
        _streak = 1;
        return _quality;
      }
      _recoverStreak++;
      final held = _recoveringSince != null &&
          _now().difference(_recoveringSince!).inMilliseconds >=
              profile.recoverHoldMs;
      if (_recoverStreak >= profile.recoverConfirmPeriods && held) {
        // 确认完成：一次性切回 good（UI 侧据此停止呼吸、一次性切灰）。
        _quality = LinkQuality.good;
        _recoveringSince = null;
        _recoverStreak = 0;
        _pending = null;
        _streak = 0;
      }
      return _quality;
    }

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

    final upgrading = _rank(raw) > _rank(_quality);
    if (upgrading) {
      // 降级（更早）：连续 degradePeriods 个周期超阈即降级。
      if (_streak >= profile.degradePeriods) {
        _recoverFrom = raw;
        _quality = raw;
        _pending = raw;
        _streak = 0;
      }
    } else if (raw == LinkQuality.good) {
      // 恢复（更严格）：任何降级态都不能直接跳灰，必须先进入恢复确认。
      if (_streak >= profile.recoverConfirmPeriods) {
        _recoverFrom = _quality;
        _quality = LinkQuality.recovering;
        _recoveringSince = _now();
        _recoverStreak = _streak;
        _pending = null;
        _streak = 0;
      }
    } else {
      // severe → weak 的同向好转：直接跟随，不经过确认态。
      if (_streak >= profile.degradePeriods) {
        _recoverFrom = raw;
        _quality = raw;
        _pending = raw;
        _streak = 0;
      }
    }
    return _quality;
  }

  LinkQuality _rawEvaluate() {
    final rttHigh = lastRtt != null && lastRtt! > weakRttMs;
    final jitterHigh = _jitter > weakJitterMs;
    final lossHigh = lossRate > weakLossRate;
    final reconnectHigh = reconnectCount >= weakReconnectCount;

    // 严重档：任一指标越过严重阈值，或连续丢包达到确认周期数。
    if ((lastRtt != null && lastRtt! > severeRttMs) ||
        _jitter > severeJitterMs ||
        _consecutiveLoss >= severeConsecutiveLoss) {
      return LinkQuality.severe;
    }
    // 弱网档：至少两项越过 weak 阈值（单项不降级，抗噪）。
    // 「连续 2 个采样周期」的确认由 evaluate() 的 degradePeriods 保证。
    final weakHits = [
      rttHigh,
      jitterHigh,
      lossHigh,
      reconnectHigh,
    ].where((hit) => hit).length;
    if (weakHits >= 2) return LinkQuality.weak;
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
    LinkQuality.recovering => 1,
    LinkQuality.weak => 1,
    LinkQuality.severe => 2,
  };
}

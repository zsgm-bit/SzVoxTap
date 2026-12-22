import 'dart:async';

/// 输入法出字模式的自动发送门控（模式 1 · 系统输入法文字）。
///
/// 借鉴 VoiceInput2PC 的 CommitTracker 状态机，解决三个问题：
/// 1. 判稳：文字停止变化 [delayMs] 后才认为一句说完，避免 composing 中间态漏字/重复发；
/// 2. 前缀保护：只发相对「已发送前缀」的新增后缀，不重复发送整段；
/// 3. 冲突检测：若当前文本不再以已发送前缀开头（用户改动了旧文字），
///    取消待发送并进入冲突态，等待用户手动处理，避免误删电脑上的文字。
///
/// 纯逻辑 [pendingSuffix] 与调度分离，便于单测。
class ImeAutoSendGate {
  ImeAutoSendGate({
    required this._autoSend,
    required this._delayMs,
    this.onReady,
  });

  bool _autoSend;
  int _delayMs;
  final void Function(String suffix)? onReady;

  String _sentPrefix = '';
  String _draft = '';
  String _pendingSnapshot = '';
  Timer? _timer;
  bool _conflicting = false;

  bool get autoSend => _autoSend;
  bool get conflicting => _conflicting;
  String get sentPrefix => _sentPrefix;
  String get draft => _draft;

  void setAutoSend(bool value) {
    _autoSend = value;
    if (!value) cancelPending();
  }

  /// 运行时调整判稳延迟（设置页改延迟后立即生效：已排队的计时按新值重启）。
  void setDelayMs(int value) {
    if (value == _delayMs) return;
    _delayMs = value;
    _schedule();
  }

  /// 按当前草稿与开关状态（重）排判稳定时器。
  void _schedule() {
    _timer?.cancel();
    _timer = null;
    if (!_autoSend) return;
    // 已触发但还没收到发送回执，不重复排队
    if (_pendingSnapshot.isNotEmpty && _pendingSnapshot == _draft) return;
    if (pendingSuffix(_sentPrefix, _draft) == null) return;
    _timer = Timer(Duration(milliseconds: _delayMs), () {
      _timer = null;
      final snapshot = _draft;
      final ready = pendingSuffix(_sentPrefix, snapshot);
      if (ready != null && _autoSend) {
        _pendingSnapshot = snapshot;
        onReady?.call(ready);
      }
    });
  }

  /// 纯逻辑：给定已发送前缀与当前草稿，返回待发送的新增后缀。
  /// 返回 null 表示冲突（草稿不再以前缀开头）或无新增内容。
  static String? pendingSuffix(String sentPrefix, String draft) {
    if (!draft.startsWith(sentPrefix)) return null;
    final suffix = draft.substring(sentPrefix.length);
    if (suffix.isEmpty) return null;
    return suffix;
  }

  /// 观察到文本变化。每次变化都重置判稳计时器。
  void observe(String text) {
    _draft = text;
    final suffix = pendingSuffix(_sentPrefix, text);
    if (suffix == null) {
      // 冲突（旧文字被改写）或无新增：取消待发送
      _conflicting = text.startsWith(_sentPrefix) ? false : _sentPrefix.isNotEmpty;
      cancelPending();
      return;
    }
    _conflicting = false;
    _schedule();
  }

  /// 发送成功回执：把已发送前缀推进到判稳时的快照。
  void markSent() {
    if (_pendingSnapshot.startsWith(_sentPrefix)) {
      _sentPrefix = _pendingSnapshot;
    }
    _timer?.cancel();
    _timer = null;
  }

  /// 重置（新会话 / 用户清空输入框）。
  void reset({String retainedDraft = ''}) {
    cancelPending();
    _sentPrefix = '';
    _draft = retainedDraft;
    _pendingSnapshot = '';
    _conflicting = false;
  }

  void cancelPending() {
    _timer?.cancel();
    _timer = null;
  }

  void dispose() => cancelPending();
}

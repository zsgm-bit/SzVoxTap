import 'dart:async';
import 'dart:collection';
import 'dart:convert';

import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';

import 'native_bridge.dart';

/// 调试日志：环形缓冲 + 捕获 `debugPrint`，供 App 内 Debug 模式展示与复制。
///
/// 打开 [setForward] 后会把新日志按批经 CTRL 通道（`{"cmd":"debug"}`）
/// 转发到电脑端，连不上时在本地暂存，重连后自动补发。
class DebugLog extends ChangeNotifier {
  DebugLog._();
  static final DebugLog instance = DebugLog._();

  static const int maxLines = 400;
  static const int _maxOutbox = 800;
  static const int _batchSize = 40;

  final ListQueue<String> _lines = ListQueue<String>();
  final ListQueue<String> _outbox = ListQueue<String>();
  bool _installed = false;

  bool _forward = false;
  bool _sending = false;
  int _forwarded = 0;
  int _dropped = 0;
  Timer? _flushTimer;

  List<String> get lines => List<String>.unmodifiable(_lines);

  /// 是否正在把日志转发到电脑端。
  bool get forwardEnabled => _forward;

  /// 已成功转发到电脑端的日志条数。
  int get forwardedCount => _forwarded;

  /// 因队列过长被丢弃的条数。
  int get droppedCount => _dropped;

  /// 待转发条数。
  int get pendingCount => _outbox.length;

  /// 接管 `debugPrint`：原日志照常输出，同时记入环形缓冲。
  void install() {
    if (_installed) return;
    _installed = true;
    final original = debugPrint;
    debugPrint = (String? message, {int? wrapWidth}) {
      original(message, wrapWidth: wrapWidth);
      add(message ?? '');
    };
  }

  void add(String message) {
    final text = message.trimRight();
    if (text.isEmpty) return;
    final now = DateTime.now();
    String two(int v) => v.toString().padLeft(2, '0');
    final ts = '${two(now.hour)}:${two(now.minute)}:${two(now.second)}'
        '.${now.millisecond.toString().padLeft(3, '0')}';
    final line = '[$ts] $text';
    _lines.addLast(line);
    while (_lines.length > maxLines) {
      _lines.removeFirst();
    }
    _enqueueForward(line);
    if (hasListeners) notifyListeners();
  }

  /// 打开/关闭转发到电脑端。Debug 包与正式版通用。
  void setForward(bool on) {
    if (_forward == on) return;
    _forward = on;
    if (on) {
      _flushTimer ??= Timer.periodic(
          const Duration(milliseconds: 1200), (_) => _flushForward());
      _flushForward();
    } else {
      _flushTimer?.cancel();
      _flushTimer = null;
      _outbox.clear();
    }
    if (hasListeners) notifyListeners();
  }

  void _enqueueForward(String line) {
    if (!_forward) return;
    _outbox.addLast(line);
    while (_outbox.length > _maxOutbox) {
      _outbox.removeFirst();
      _dropped++;
    }
    if (_outbox.length >= 24) _flushForward();
  }

  Future<void> _flushForward() async {
    if (_sending || !_forward || _outbox.isEmpty) return;
    _sending = true;
    final batch = <String>[];
    while (_outbox.isNotEmpty && batch.length < _batchSize) {
      batch.add(_outbox.removeFirst());
    }
    try {
      final ok = await NativeBridge.instance.ctrlSend(jsonEncode({
        'cmd': 'debug',
        'app': 'android',
        'lines': batch,
      }));
      if (ok) {
        _forwarded += batch.length;
      } else {
        // 当前没有链路：放回队首，等重连后的下一次定时冲刷
        _requeue(batch);
      }
    } catch (_) {
      _requeue(batch);
    } finally {
      _sending = false;
      if (hasListeners) notifyListeners();
    }
  }

  void _requeue(List<String> batch) {
    for (final line in batch.reversed) {
      _outbox.addFirst(line);
    }
    while (_outbox.length > _maxOutbox) {
      _outbox.removeFirst();
      _dropped++;
    }
  }

  void clear() {
    _lines.clear();
    notifyListeners();
  }

  Future<void> copyToClipboard() async {
    final text = _lines.isEmpty ? '(暂无调试日志)' : _lines.join('\n');
    await Clipboard.setData(ClipboardData(text: text));
  }
}

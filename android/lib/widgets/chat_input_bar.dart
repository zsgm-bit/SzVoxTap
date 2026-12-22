import 'dart:async';

import 'package:flutter/services.dart';
import 'package:material_ui/material_ui.dart';

import '../services/app_settings.dart';
import '../services/audio_service.dart';
import '../services/ime_auto_send.dart';
import '../services/native_bridge.dart';

/// 底部输入栏（参考豆包手机版 / 微信输入框）：圆角输入框 + 语音按钮 + 发送按钮
///
/// 文本框规则（模式 2 / 模式 4）：
/// - 默认 1 行、文字严格垂直居中；
/// - 内容变多自动撑高，最多 10 行，超出后可上下拖动滚动查看；
/// - 模式 4（音频流直传）在文本输入到第 3 行起显示融入背景的「撑开」按钮，
///   点击进入全屏输入页（与主输入框共用同一个 controller，可发送 / 收起）。
class ChatInputBar extends StatefulWidget {
  const ChatInputBar({super.key});

  @override
  State<ChatInputBar> createState() => _ChatInputBarState();
}

class _ChatInputBarState extends State<ChatInputBar> {
  /// 单行字高 14 × 1.35 = 18.9，盒高 46 时上下各留 ~13.5，视觉上居中。
  static const _fontSize = 14.0;
  static const _lineHeight = 1.35;
  static const _maxLines = 10;

  final _controller = TextEditingController();
  final _settings = AppSettings.instance;
  late final ImeAutoSendGate _gate;
  bool _sending = false;
  bool _autoSending = false;
  bool _sendFailed = false;
  bool _textMode = false;

  @override
  void initState() {
    super.initState();
    _gate = ImeAutoSendGate(
      autoSend: AudioService.instance.mode == VoiceMode.imeAutoSend,
      delayMs: _settings.imeAutoSendDelay,
      onReady: _onAutoSend,
    );
    _settings.addListener(_onSettingsChanged);
    AudioService.instance.addListener(_onAudioChanged);
    _controller.addListener(_onDraftChanged);
  }

  /// 文本变化时刷新：用于判断是否已输入到第 3 行（显示左上角撑开按钮）。
  void _onDraftChanged() {
    if (mounted) setState(() {});
  }

  /// 估算文本在给定宽度下会占几行（与输入框同字体 / 行高）。
  int _textLines(String text, double maxWidth) {
    if (text.isEmpty) return 1;
    final painter = TextPainter(
      text: TextSpan(
        text: text,
        style: const TextStyle(
          fontSize: _fontSize,
          height: _lineHeight,
          color: Color(0xFFD5DBE5),
        ),
      ),
      textDirection: TextDirection.ltr,
      maxLines: null,
    );
    painter.layout(maxWidth: maxWidth > 0 ? maxWidth : 1);
    final lines = painter.computeLineMetrics().length;
    painter.dispose();
    return lines < 1 ? 1 : lines;
  }

  /// 只有「模式 2 · 输入法自动发送」才自动发送；模式 1 仅在输入框手动点发送。
  bool get _autoSendMode => AudioService.instance.mode == VoiceMode.imeAutoSend;

  void _onSettingsChanged() {
    _gate.setAutoSend(_autoSendMode);
    _gate.setDelayMs(_settings.imeAutoSendDelay);
  }

  /// 切出「输入法自动发送」模式时取消尚未触发的判稳定时，避免切走后还在自动发送。
  void _onAudioChanged() {
    _gate.setAutoSend(_autoSendMode);
    if (!_autoSendMode) {
      _gate.cancelPending();
    }
  }

  /// 自动发送判稳后触发：只发新增后缀，成功后推进已发送前缀。
  Future<void> _onAutoSend(String suffix) async {
    if (_autoSending) return; // 上一次还没回执，不并发注入，避免乱序
    _autoSending = true;
    try {
      final ok = await NativeBridge.instance.textSend(suffix);
      if (!mounted) return;
      setState(() => _sendFailed = !ok);
      if (ok) {
        _gate.markSent();
        // 发送成功后清空输入框并重置前缀基准：下一句从空框开始，
        // 避免旧文字越积越长，也避免用户手改旧文字后触发前缀冲突导致自动发送静默失效。
        _controller.clear();
        _gate.reset();
      } else {
        // 发送失败不推进前缀，且临时露出手动发送按钮，避免文字卡在输入框。
        debugPrint('输入法出字：自动发送失败（未连接电脑？），文字保留待手动发送');
        ScaffoldMessenger.of(context).showSnackBar(
          const SnackBar(
            content: Text('自动发送失败，文字已保留，点箭头可手动发送'),
            backgroundColor: Color(0xFFE85D5D),
          ),
        );
      }
    } finally {
      _autoSending = false;
    }
  }

  /// 输入法文字变化时喂给门控（判稳 + 前缀保护 + 冲突检测）。
  void _onTextChanged(String text) {
    if (_autoSendMode) {
      _gate.observe(text);
    }
  }

  @override
  void dispose() {
    _settings.removeListener(_onSettingsChanged);
    AudioService.instance.removeListener(_onAudioChanged);
    _gate.dispose();
    _controller.removeListener(_onDraftChanged);
    _controller.dispose();
    super.dispose();
  }

  /// 手动发送：把整段文字发给电脑（供「自动发送」关闭时用，或主动补发）。
  Future<void> _send() async {
    final text = _controller.text.trim();
    if (text.isEmpty || _sending) return;
    setState(() => _sending = true);
    HapticFeedback.lightImpact();
    final ok = await NativeBridge.instance.textSend(text);
    if (!mounted) return;
    setState(() {
      _sending = false;
      if (ok) {
        _controller.clear();
        _sendFailed = false;
        _gate.reset(); // 手动发送后重置前缀基准，避免与自动发送重复
      }
    });
    if (!ok) {
      ScaffoldMessenger.of(context).showSnackBar(
        const SnackBar(
          content: Text('未连接电脑，文字没发出去'),
          backgroundColor: Color(0xFFE85D5D),
        ),
      );
    }
  }

  /// 全屏输入页的发送：成功后清空输入框并重置门控；失败保留文字。
  Future<bool> _sendFromFullScreen(String text) async {
    final ok = await NativeBridge.instance.textSend(text);
    if (!mounted) return ok;
    if (ok) {
      _gate.reset();
      setState(() {
        _controller.clear();
        _sendFailed = false;
      });
    } else {
      setState(() => _sendFailed = true);
    }
    return ok;
  }

  Future<void> _openFullScreen(String hint) async {
    FocusScope.of(context).unfocus();
    await Navigator.of(context).push(
      MaterialPageRoute<void>(
        builder: (_) => _FullScreenInputPage(
          controller: _controller,
          hintText: hint,
          onSend: _sendFromFullScreen,
        ),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    // 选中模式 1 / 模式 2（手机输入法出字）时强制显示输入框；其余模式沿用手动切换。
    return AnimatedBuilder(
      animation: Listenable.merge([AudioService.instance, _settings]),
      builder: (context, _) {
        final mode = AudioService.instance.mode;
        final imeMode = mode.isImeText;
        final showText = _textMode || imeMode;
        final autoSend = mode == VoiceMode.imeAutoSend;
        // 模式 4（音频流直传）的文本输入：输入到第 3 行起可全屏撑开
        final canExpand = showText && mode == VoiceMode.audioStream;
        final showSend = showText && (!autoSend || _sendFailed);
        final hint = imeMode
            ? (autoSend ? '输入法说话，自动发到电脑' : '输入法说话，点箭头发送')
            : '输入文字，发送到电脑';
        return LayoutBuilder(
          builder: (context, constraints) {
            // 输入框内文本可用宽度：整行 - 左侧切换按钮(46+8) - 发送按钮(8+46)
            // - 输入框左右内边距(16+16)与边框(2)
            final boxWidth =
                constraints.maxWidth - 46 - 8 - (showSend ? 54 : 0);
            final textWidth = boxWidth - 16 - 16 - 2;
            final lines = _textLines(_controller.text, textWidth);
            // 撑开按钮：文本输入到第 3 行起才显示，位于语音/文本切换按钮正上方，
            // 并随输入框撑开的高度固定在最上方。
            final showExpand = canExpand && lines >= 3;
            return Stack(
              clipBehavior: Clip.none,
              children: [
                Row(
                  crossAxisAlignment: CrossAxisAlignment.end,
                  children: [
                    GestureDetector(
                      onTap: imeMode
                          ? null
                          : () => setState(() => _textMode = !_textMode),
                      child: Container(
                        width: 46,
                        height: 46,
                        decoration: BoxDecoration(
                          color: const Color(0xFF1A1F27),
                          borderRadius: BorderRadius.circular(12),
                          border: Border.all(color: const Color(0xFF2C323D)),
                        ),
                        child: Icon(
                          showText
                              ? Icons.mic_none_rounded
                              : Icons.keyboard_outlined,
                          size: 20,
                          color: imeMode
                              ? const Color(0xFF5E6675)
                              : const Color(0xFF9AA3B2),
                        ),
                      ),
                    ),
                    const SizedBox(width: 8),
                    if (showText)
                      Expanded(
                        // 输入框：默认 1 行 46 高、文字垂直居中；内容变多自动撑高，
                        // 最多 10 行，再超出由 TextField 内部滚动（可按住上下拖动查看）。
                        child: Container(
                          constraints: const BoxConstraints(minHeight: 46),
                          alignment: Alignment.center,
                          padding: const EdgeInsets.symmetric(
                            horizontal: 16,
                            vertical: 10,
                          ),
                          decoration: BoxDecoration(
                            color: const Color(0xFF1A1F27),
                            borderRadius: BorderRadius.circular(12),
                            border: Border.all(color: const Color(0xFF2C323D)),
                          ),
                          child: TextField(
                            controller: _controller,
                            style: const TextStyle(
                              fontSize: _fontSize,
                              height: _lineHeight,
                              color: Color(0xFFD5DBE5),
                            ),
                            minLines: 1,
                            maxLines: _maxLines,
                            keyboardType: TextInputType.multiline,
                            textInputAction: TextInputAction.newline,
                            textAlignVertical: TextAlignVertical.center,
                            onChanged: _onTextChanged,
                            decoration: InputDecoration(
                              // 去掉 TextField 自带内边距，让文字/提示严格垂直居中
                              isDense: true,
                              isCollapsed: true,
                              contentPadding: EdgeInsets.zero,
                              border: InputBorder.none,
                              hintText: hint,
                              hintStyle: const TextStyle(
                                fontSize: _fontSize,
                                height: _lineHeight,
                                color: Color(0xFF5E6675),
                              ),
                            ),
                          ),
                        ),
                      )
                    else
                      const Expanded(child: _MicButton()),
                    if (showSend) ...[
                      const SizedBox(width: 8),
                      _SendButton(busy: _sending, onTap: _send),
                    ],
                  ],
                ),
                if (showExpand)
                  Positioned(
                    // 与左侧 46×46 切换按钮水平居中，并钉在输入栏最上方
                    left: 9,
                    top: 2,
                    child: _ExpandButton(onTap: () => _openFullScreen(hint)),
                  ),
              ],
            );
          },
        );
      },
    );
  }
}

/// 「撑开」按钮：文本输入到第 3 行起显示在左侧语音/文本切换按钮正上方，
/// 并随输入框撑开的高度固定在最上方；透明底融入背景，点击进入全屏输入。
class _ExpandButton extends StatelessWidget {
  const _ExpandButton({required this.onTap});

  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    return GestureDetector(
      behavior: HitTestBehavior.opaque,
      onTap: onTap,
      child: Container(
        width: 28,
        height: 28,
        alignment: Alignment.center,
        color: Colors.transparent,
        child: const Icon(
          Icons.open_in_full_rounded,
          size: 15,
          color: Color(0xFF6E7686),
        ),
      ),
    );
  }
}

/// 全屏输入页：深色背景 + 顶栏（收起 / 标题）+ 铺满的输入区 + 底部发送条。
/// 与主输入框共用同一个 [TextEditingController]，收起后文字自动回流。
class _FullScreenInputPage extends StatefulWidget {
  const _FullScreenInputPage({
    required this.controller,
    required this.hintText,
    required this.onSend,
  });

  final TextEditingController controller;
  final String hintText;
  final Future<bool> Function(String text) onSend;

  @override
  State<_FullScreenInputPage> createState() => _FullScreenInputPageState();
}

class _FullScreenInputPageState extends State<_FullScreenInputPage> {
  bool _sending = false;
  bool _failed = false;

  @override
  void initState() {
    super.initState();
    widget.controller.addListener(_onText);
  }

  @override
  void dispose() {
    widget.controller.removeListener(_onText);
    super.dispose();
  }

  void _onText() {
    if (mounted) setState(() => _failed = false);
  }

  Future<void> _send() async {
    final text = widget.controller.text.trim();
    if (text.isEmpty || _sending) return;
    HapticFeedback.lightImpact();
    setState(() {
      _sending = true;
      _failed = false;
    });
    final ok = await widget.onSend(text);
    if (!mounted) return;
    if (ok) {
      Navigator.of(context).maybePop();
      return;
    }
    setState(() {
      _sending = false;
      _failed = true;
    });
    ScaffoldMessenger.of(context).showSnackBar(
      const SnackBar(
        content: Text('未连接电脑，文字没发出去'),
        backgroundColor: Color(0xFFE85D5D),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final hasText = widget.controller.text.trim().isNotEmpty;
    return Scaffold(
      backgroundColor: const Color(0xFF0D0F13),
      resizeToAvoidBottomInset: true,
      body: SafeArea(
        child: Column(
          children: [
            SizedBox(
              height: 52,
              child: Row(
                children: [
                  const SizedBox(width: 6),
                  GestureDetector(
                    behavior: HitTestBehavior.opaque,
                    onTap: () => Navigator.of(context).maybePop(),
                    child: const Padding(
                      padding: EdgeInsets.all(8),
                      child: Icon(
                        Icons.keyboard_arrow_down_rounded,
                        size: 26,
                        color: Color(0xFF9AA3B2),
                      ),
                    ),
                  ),
                  const SizedBox(width: 2),
                  const Expanded(
                    child: Text(
                      '输入文字',
                      style: TextStyle(
                        fontSize: 15,
                        fontWeight: FontWeight.w600,
                        color: Color(0xFFE5E9F0),
                      ),
                    ),
                  ),
                  const SizedBox(width: 8),
                ],
              ),
            ),
            Container(height: 1, color: const Color(0xFF1C212B)),
            Expanded(
              child: Padding(
                padding: const EdgeInsets.fromLTRB(18, 12, 18, 12),
                child: TextField(
                  controller: widget.controller,
                  autofocus: true,
                  expands: true,
                  maxLines: null,
                  minLines: null,
                  textAlignVertical: TextAlignVertical.top,
                  keyboardType: TextInputType.multiline,
                  textInputAction: TextInputAction.newline,
                  style: const TextStyle(
                    fontSize: 16,
                    height: 1.5,
                    color: Color(0xFFD5DBE5),
                  ),
                  decoration: InputDecoration(
                    isCollapsed: true,
                    contentPadding: EdgeInsets.zero,
                    border: InputBorder.none,
                    hintText: widget.hintText,
                    hintStyle: const TextStyle(
                      fontSize: 16,
                      height: 1.5,
                      color: Color(0xFF5E6675),
                    ),
                  ),
                ),
              ),
            ),
            Container(
              decoration: const BoxDecoration(
                border: Border(top: BorderSide(color: Color(0xFF1C212B))),
              ),
              padding: const EdgeInsets.fromLTRB(16, 8, 16, 8),
              child: Row(
                children: [
                  Expanded(
                    child: _failed
                        ? const Text(
                            '未连接电脑，文字已保留',
                            style: TextStyle(
                              fontSize: 11.5,
                              color: Color(0xFFE85D5D),
                            ),
                            maxLines: 1,
                            overflow: TextOverflow.ellipsis,
                          )
                        : const SizedBox.shrink(),
                  ),
                  GestureDetector(
                    behavior: HitTestBehavior.opaque,
                    onTap: hasText && !_sending ? _send : null,
                    child: Container(
                      height: 36,
                      constraints: const BoxConstraints(minWidth: 78),
                      alignment: Alignment.center,
                      padding: const EdgeInsets.symmetric(horizontal: 18),
                      decoration: BoxDecoration(
                        color: hasText
                            ? const Color(0xFF00B578)
                            : const Color(0xFF1A1F27),
                        borderRadius: BorderRadius.circular(18),
                        border: Border.all(
                          color: hasText
                              ? const Color(0xFF00B578)
                              : const Color(0xFF2C323D),
                        ),
                      ),
                      child: _sending
                          ? const SizedBox(
                              width: 16,
                              height: 16,
                              child: CircularProgressIndicator(
                                strokeWidth: 2,
                                color: Colors.white,
                              ),
                            )
                          : Text(
                              '发送',
                              style: TextStyle(
                                fontSize: 13.5,
                                fontWeight: FontWeight.w600,
                                color: hasText
                                    ? Colors.white
                                    : const Color(0xFF5E6675),
                              ),
                            ),
                    ),
                  ),
                ],
              ),
            ),
          ],
        ),
      ),
    );
  }
}

class _SendButton extends StatelessWidget {
  const _SendButton({required this.busy, required this.onTap});

  final bool busy;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    return GestureDetector(
      onTap: onTap,
      child: Container(
        width: 46,
        height: 46,
        decoration: const BoxDecoration(
          color: Color(0xFF00B578),
          shape: BoxShape.circle,
        ),
        child: busy
            ? const Padding(
                padding: EdgeInsets.all(13),
                child: CircularProgressIndicator(
                  strokeWidth: 2,
                  color: Colors.white,
                ),
              )
            : const Icon(
                Icons.arrow_upward_rounded,
                color: Colors.white,
                size: 22,
              ),
      ),
    );
  }
}

/// 语音按钮：
/// - 点按（短按抬起）：开启 / 关闭「语音常开」，电脑端持续分段识别；
/// - 长按（按住 ≥300ms）：语音条输入，按下即说、松手发送；
/// - 语音常开或录音中轻点：结束当前会话。
class _MicButton extends StatefulWidget {
  const _MicButton();

  @override
  State<_MicButton> createState() => _MicButtonState();
}

class _MicButtonState extends State<_MicButton> {
  static const _green = Color(0xFF26B36B);
  static const _red = Color(0xFFE5484D);
  static const _holdDelay = Duration(milliseconds: 300);
  static const _moveSlop = 16.0;

  int? _pointer;
  Offset? _downPos;
  Timer? _holdTimer;
  bool _holding = false;

  void _startHold() {
    if (_holding) return;
    _holding = true;
    _holdTimer?.cancel();
    _holdTimer = null;
    HapticFeedback.selectionClick();
    unawaited(AudioService.instance.beginHold());
    if (mounted) setState(() {});
  }

  void _clearPress() {
    _holdTimer?.cancel();
    _holdTimer = null;
    _pointer = null;
    _downPos = null;
    _holding = false;
  }

  void _down(PointerDownEvent event) {
    final audio = AudioService.instance;
    HapticFeedback.lightImpact();
    if (audio.alwaysOn) {
      // 常开中：轻点一下结束常开
      _clearPress();
      unawaited(audio.setAlwaysOn(false));
      return;
    }
    if (audio.recording) {
      // 五指点按开启的单次录音：再点一下结束
      _clearPress();
      unawaited(audio.stopAll());
      return;
    }
    _pointer = event.pointer;
    _downPos = event.localPosition;
    _holding = false;
    _holdTimer?.cancel();
    // 未到长按阈值前不启动录音：短按抬起走「语音常开」，走权限流程时也不会被 pointer cancel 打断
    _holdTimer = Timer(_holdDelay, _startHold);
  }

  void _move(PointerMoveEvent event) {
    if (_pointer != event.pointer || _holding) return;
    final start = _downPos;
    if (start != null && (event.localPosition - start).distance > _moveSlop) {
      // 还没到长按时长就明显拖动：直接进入按住说话，避免误触常开
      _startHold();
    }
  }

  void _up(PointerEvent event) {
    if (_pointer != event.pointer) return;
    final wasHolding = _holding;
    _clearPress();
    if (wasHolding) {
      // 语音条输入：松手结束并发送
      unawaited(AudioService.instance.endHold());
    } else {
      // 点按：切换语音常开（持续录音，边说边分句上屏）
      unawaited(AudioService.instance.setAlwaysOn(true));
    }
    if (mounted) setState(() {});
  }

  void _cancel(PointerEvent event) {
    if (_pointer != event.pointer) return;
    final wasHolding = _holding;
    _clearPress();
    if (wasHolding) {
      unawaited(AudioService.instance.endHold());
    }
    if (mounted) setState(() {});
  }

  @override
  void dispose() {
    _holdTimer?.cancel();
    if (_holding) {
      _holding = false;
      unawaited(AudioService.instance.endHold());
    }
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final audio = AudioService.instance;
    return AnimatedBuilder(
      animation: audio,
      builder: (context, _) {
        final recording = audio.recording;
        final locked = audio.alwaysOn;
        final holding = audio.holding;
        final active = locked || recording;
        final bg = locked
            ? _red
            : (recording ? _green : const Color(0xFF1A1F27));
        final border = locked
            ? const Color(0xFFFF9AA0)
            : (recording ? const Color(0xFF7BE0AE) : const Color(0xFF2C323D));
        final label = locked
            ? '语音常开中 · 点一下结束'
            : (holding
                  ? '语音条输入 · 松手发送'
                  : (recording ? '录音中 · 点一下结束' : '点按语音常开 · 长按语音条'));
        return Listener(
          behavior: HitTestBehavior.opaque,
          onPointerDown: _down,
          onPointerMove: _move,
          onPointerUp: _up,
          onPointerCancel: _cancel,
          child: AnimatedContainer(
            duration: const Duration(milliseconds: 120),
            width: double.infinity,
            height: 46,
            decoration: BoxDecoration(
              color: bg,
              borderRadius: BorderRadius.circular(12),
              border: Border.all(color: border),
            ),
            child: Center(
              child: Text(
                label,
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
                style: TextStyle(
                  fontSize: 12.5,
                  fontWeight: active ? FontWeight.w600 : FontWeight.w400,
                  color: active ? Colors.white : const Color(0xFF6E7686),
                ),
              ),
            ),
          ),
        );
      },
    );
  }
}

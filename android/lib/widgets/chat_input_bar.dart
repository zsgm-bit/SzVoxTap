import 'dart:async';

import 'package:flutter/services.dart';
import 'package:material_ui/material_ui.dart';

import '../services/audio_service.dart';
import '../services/native_bridge.dart';

/// 底部输入栏（参考豆包手机版）：圆角输入框 + 语音按钮 + 发送按钮
class ChatInputBar extends StatefulWidget {
  const ChatInputBar({super.key});

  @override
  State<ChatInputBar> createState() => _ChatInputBarState();
}

class _ChatInputBarState extends State<ChatInputBar> {
  final _controller = TextEditingController();
  bool _sending = false;
  bool _textMode = false;

  @override
  void dispose() {
    _controller.dispose();
    super.dispose();
  }

  Future<void> _send() async {
    final text = _controller.text.trim();
    if (text.isEmpty || _sending) return;
    setState(() => _sending = true);
    HapticFeedback.lightImpact();
    final ok = await NativeBridge.instance.textSend(text);
    if (!mounted) return;
    setState(() {
      _sending = false;
      if (ok) _controller.clear();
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

  @override
  Widget build(BuildContext context) {
    return Row(
      children: [
        GestureDetector(
          onTap: () => setState(() => _textMode = !_textMode),
          child: Container(
            width: 46,
            height: 46,
            decoration: BoxDecoration(
              color: const Color(0xFF1A1F27),
              borderRadius: BorderRadius.circular(12),
              border: Border.all(color: const Color(0xFF2C323D)),
            ),
            child: Icon(
              _textMode ? Icons.mic_none_rounded : Icons.keyboard_outlined,
              size: 20,
              color: const Color(0xFF9AA3B2),
            ),
          ),
        ),
        const SizedBox(width: 8),
        if (_textMode)
          Expanded(
            child: Container(
              height: 46,
              padding: const EdgeInsets.symmetric(horizontal: 16),
              decoration: BoxDecoration(
                color: const Color(0xFF1A1F27),
                borderRadius: BorderRadius.circular(12),
                border: Border.all(color: const Color(0xFF2C323D)),
              ),
              child: TextField(
                controller: _controller,
                style: const TextStyle(fontSize: 13, color: Color(0xFFD5DBE5)),
                textAlignVertical: TextAlignVertical.center,
                textInputAction: TextInputAction.send,
                onSubmitted: (_) => _send(),
                decoration: const InputDecoration(
                  isDense: true,
                  border: InputBorder.none,
                  hintText: '输入文字，发送到电脑…',
                  hintStyle: TextStyle(fontSize: 13, color: Color(0xFF5E6675)),
                ),
              ),
            ),
          )
        else
          const Expanded(child: _MicButton()),
        if (_textMode) ...[
          const SizedBox(width: 8),
          _SendButton(busy: _sending, onTap: _send),
        ],
      ],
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
                    strokeWidth: 2, color: Colors.white),
              )
            : const Icon(Icons.arrow_upward_rounded,
                color: Colors.white, size: 22),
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
      // 点按：切换语音常开（持续录音，电脑端边说边分句上屏）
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
                : (recording
                    ? '录音中 · 点一下结束'
                    : '点按语音常开 · 长按语音条'));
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

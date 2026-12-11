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

/// 语音按钮：一套按键两种用法
///
/// - **按住说话（PPT）**：按下变绿开始录音，松手立刻停止并上屏
/// - **长按 2 秒**：变红进入「锁定录音」，松手也不会停；红色状态下点一下才关闭
class _MicButton extends StatefulWidget {
  const _MicButton();

  @override
  State<_MicButton> createState() => _MicButtonState();
}

class _MicButtonState extends State<_MicButton> {
  static const _green = Color(0xFF26B36B);
  static const _red = Color(0xFFE5484D);

  Timer? _holdTimer;
  bool _pressed = false;
  bool _locked = false;

  Future<void> _startRec() async {
    if (!AudioService.instance.recording) {
      await AudioService.instance.start();
    }
  }

  Future<void> _stopRec() async {
    if (AudioService.instance.recording) {
      await AudioService.instance.stop();
    }
  }

  void _down() {
    HapticFeedback.lightImpact();
    // 红色（已锁定）：这次点击是「关闭」
    if (_locked) {
      _locked = false;
      _pressed = false;
      _stopRec();
      setState(() {});
      return;
    }
    _pressed = true;
    _startRec();
    _holdTimer?.cancel();
    _holdTimer = Timer(const Duration(seconds: 2), () {
      if (!mounted || !_pressed) return;
      setState(() => _locked = true);
      HapticFeedback.mediumImpact();
    });
    setState(() {});
  }

  void _up() {
    _holdTimer?.cancel();
    _holdTimer = null;
    if (!_pressed) return;
    _pressed = false;
    // 已锁定：松手继续录，等下一次点击关闭
    if (!_locked) _stopRec();
    setState(() {});
  }

  void _cancel() {
    _holdTimer?.cancel();
    _holdTimer = null;
    if (_pressed && !_locked) _stopRec();
    _pressed = false;
    setState(() {});
  }

  @override
  void dispose() {
    _holdTimer?.cancel();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final audio = AudioService.instance;
    return AnimatedBuilder(
      animation: audio,
      builder: (context, _) {
        final recording = audio.recording;
        final locked = _locked;
        final active = locked || recording;
        final bg = locked
            ? _red
            : (recording ? _green : const Color(0xFF1A1F27));
        final border = locked
            ? const Color(0xFFFF9AA0)
            : (recording ? const Color(0xFF7BE0AE) : const Color(0xFF2C323D));
        final label = locked
            ? '锁定中 · 点一下结束'
            : (recording ? '松手发送…' : '按住 说话');
        return GestureDetector(
          onTapDown: (_) => _down(),
          onTapUp: (_) => _up(),
          onTapCancel: _cancel,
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

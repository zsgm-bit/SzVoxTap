import 'dart:async';

import 'package:flutter/services.dart';
import 'package:material_ui/material_ui.dart';

import '../services/audio_service.dart';

/// 大号「按住说话」按钮：
/// - 按下即开始录音，松手/取消立刻结束并发送；
/// - 按住时左滑超过 30px 可升级为语音常开（松手继续录，再点停止）；
/// - 语音常开中轻点按钮即可结束。
class PttButton extends StatefulWidget {
  const PttButton({super.key});

  @override
  State<PttButton> createState() => _PttButtonState();
}

class _PttButtonState extends State<PttButton> {
  int? _pointer;
  Offset _startPoint = Offset.zero;
  bool _slideTriggered = false;

  static const _panThreshold = 30.0;

  void _vibe() => HapticFeedback.lightImpact();

  void _down(PointerDownEvent event) {
    final audio = AudioService.instance;
    if (audio.alwaysOn) {
      _pointer = null;
      unawaited(audio.setAlwaysOn(false));
      return;
    }
    if (audio.recording) {
      _pointer = null;
      unawaited(audio.stopAll());
      return;
    }
    _pointer = event.pointer;
    _startPoint = event.localPosition;
    _slideTriggered = false;
    _vibe();
    unawaited(audio.beginHold());
    setState(() {});
  }

  void _move(PointerMoveEvent event) {
    if (_pointer != event.pointer || _slideTriggered) return;
    final audio = AudioService.instance;
    if (!audio.holding) return;
    final dx = event.localPosition.dx - _startPoint.dx;
    if (dx < -_panThreshold) {
      _slideTriggered = true;
      _vibe();
      unawaited(audio.setAlwaysOn(true));
    }
  }

  void _up(PointerEvent event) {
    if (_pointer != event.pointer) return;
    _pointer = null;
    // 已升级为常开时 endHold 不会结束常开
    unawaited(AudioService.instance.endHold());
    if (mounted) setState(() {});
  }

  @override
  void dispose() {
    if (_pointer != null) {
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
        final active = recording || locked;
        final meter =
            active ? (0.35 + audio.level * 0.65).clamp(0.0, 1.0) : 0.0;
        final label = locked
            ? '语音常开中 · 点一下结束'
            : (audio.holding
                ? '松手发送…'
                : (recording ? '录音中 · 点一下结束' : audio.status));
        return Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            Listener(
              behavior: HitTestBehavior.opaque,
              onPointerDown: _down,
              onPointerMove: _move,
              onPointerUp: _up,
              onPointerCancel: _up,
              child: Container(
                width: 82,
                height: 82,
                decoration: BoxDecoration(
                  shape: BoxShape.circle,
                  color: active
                      ? (locked
                          ? const Color(0xFFE5484D)
                          : const Color(0xFF2D6BFF))
                      : const Color(0xFF1B2029),
                  border: Border.all(
                    color: active
                        ? (locked
                            ? const Color(0xFFFF9AA0)
                            : const Color(0xFF7FA6FF))
                        : const Color(0xFF39404D),
                    width: 2,
                  ),
                  boxShadow: active
                      ? [
                          BoxShadow(
                            color: (locked
                                    ? const Color(0xFFE5484D)
                                    : const Color(0xFF2D6BFF))
                                .withValues(alpha: 0.45),
                            blurRadius: 12 + meter * 18,
                            spreadRadius: meter * 6,
                          )
                        ]
                      : null,
                ),
                child: Icon(
                  locked
                      ? Icons.stop_circle
                      : (recording
                          ? Icons.graphic_eq
                          : Icons.mic_none),
                  size: 34,
                  color: active ? Colors.white : const Color(0xFF9AA3B2),
                ),
              ),
            ),
            const SizedBox(height: 8),
            Text(
              label,
              style: TextStyle(
                fontSize: 12,
                color: locked
                    ? const Color(0xFFFF9AA0)
                    : const Color(0xFF8B94A3),
              ),
            ),
          ],
        );
      },
    );
  }
}

import 'package:flutter/services.dart';
import 'package:material_ui/material_ui.dart';

import '../services/audio_service.dart';

/// 底部「按住说话」按钮：
/// - 默认：按下 → 录音 → **松手即停**（PanStart 开始，PanEnd 停止）
/// - 左滑：按住左滑超过 30px → **锁定持续录音**（红色"录音中"提示，再点一下停）
/// - 右滑/上下滑：**不触发切换**（只认左滑，避免误触）
/// 全程加轻触感。
class PttButton extends StatefulWidget {
  const PttButton({super.key});

  @override
  State<PttButton> createState() => _PttButtonState();
}

class _PttButtonState extends State<PttButton> {
  bool _pressed = false;      // 手指当前按在按钮上
  bool _toggleHold = false;   // 锁定持续录音
  bool _slideTriggered = false; // 左滑阈值已触发（只触发一次，避免反复 setState）
  Offset _startPoint = Offset.zero;

  static const _panThreshold = 30.0;  // 左滑多少 px 切换
  static const _panDeadzone = 8.0;    // 死区：按下后先有 8px 容忍

  Future<void> _startOnce() async {
    // 只在 PanStart 时调一次，避免滑动中反复触发
    if (_toggleHold) return;
    final ok = await AudioService.instance.start();
    if (!ok && mounted) setState(() => _pressed = false);
  }

  Future<void> _stopOnce() async {
    if (!AudioService.instance.recording && !_toggleHold) return;
    await AudioService.instance.stop();
    if (_toggleHold && mounted) setState(() => _toggleHold = false);
  }

  void _vibe() => HapticFeedback.lightImpact();

  @override
  Widget build(BuildContext context) {
    final audio = AudioService.instance;
    return AnimatedBuilder(
      animation: audio,
      builder: (context, _) {
        final recording = audio.recording || _toggleHold;
        final meter = recording ? (0.35 + audio.level * 0.65).clamp(0.0, 1.0) : 0.0;
        final label = _toggleHold
            ? '🔴 锁定持续录音（再点停止）'
            : audio.status;
        return Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            GestureDetector(
              behavior: HitTestBehavior.opaque,
              // 只用 pan —— 避免 tap/pan 冲突
              onPanStart: (d) {
                _startPoint = d.localPosition;
                _slideTriggered = false;
                setState(() => _pressed = true);
                if (!_toggleHold) {
                  _startOnce();
                } else {
                  // 锁定模式下再点 → 停
                  _stopOnce();
                  _vibe();
                }
              },
              onPanUpdate: (d) {
                if (_toggleHold) return;
                final dx = d.localPosition.dx - _startPoint.dx;
                // 只有左滑 + 超过死区 + 超过阈值才切
                if (dx < -_panThreshold && !_slideTriggered) {
                  _slideTriggered = true;
                  setState(() => _toggleHold = true);
                  _vibe();
                }
              },
              onPanEnd: (_) {
                setState(() => _pressed = false);
                // 非锁定模式 → 松手就停
                if (!_toggleHold) _stopOnce();
                // 锁定模式：松手继续录，等下次点击停
              },
              onPanCancel: () {
                setState(() => _pressed = false);
                if (!_toggleHold) _stopOnce();
              },
              child: Container(
                width: 82,
                height: 82,
                decoration: BoxDecoration(
                  shape: BoxShape.circle,
                  color: recording
                      ? (_toggleHold ? const Color(0xFFE5484D) : const Color(0xFF2D6BFF))
                      : const Color(0xFF1B2029),
                  border: Border.all(
                    color: recording
                        ? (_toggleHold ? const Color(0xFFFF9AA0) : const Color(0xFF7FA6FF))
                        : const Color(0xFF39404D),
                    width: 2,
                  ),
                  boxShadow: recording
                      ? [
                          BoxShadow(
                            color: (_toggleHold ? const Color(0xFFE5484D) : const Color(0xFF2D6BFF))
                                .withValues(alpha: 0.45),
                            blurRadius: 12 + meter * 18,
                            spreadRadius: meter * 6,
                          )
                        ]
                      : null,
                ),
                child: Icon(
                  recording ? (_toggleHold ? Icons.stop_circle : Icons.graphic_eq) : Icons.mic_none,
                  size: 34,
                  color: recording ? Colors.white : const Color(0xFF9AA3B2),
                ),
              ),
            ),
            const SizedBox(height: 8),
            Text(
              label,
              style: TextStyle(
                fontSize: 12,
                color: _toggleHold ? const Color(0xFFFF9AA0) : const Color(0xFF8B94A3),
              ),
            ),
          ],
        );
      },
    );
  }
}

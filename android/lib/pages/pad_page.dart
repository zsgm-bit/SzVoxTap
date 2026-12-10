import 'dart:math' as math;

import 'package:material_ui/material_ui.dart';

import '../services/air_mouse.dart';
import '../services/app_settings.dart';
import '../services/audio_service.dart';
import '../services/ble_service.dart';
import '../services/hid_service.dart';
import '../widgets/chat_input_bar.dart';
import '../widgets/control_cluster.dart';
import '../widgets/touchpad.dart';
import '../services/transport_service.dart';
import 'settings_page.dart';

/// 一屏三区（可拖动分割）：触控板 / 方向键区 / 输入栏
class PadPage extends StatefulWidget {
  const PadPage({super.key});

  @override
  State<PadPage> createState() => _PadPageState();
}

class _PadPageState extends State<PadPage> {
  /// 触控板所占弹性比例（拖动分割线可调）
  int _topFlex = 120;

  @override
  void initState() {
    super.initState();
    _bootstrap();
  }

  Future<void> _bootstrap() async {
    try {
      await BleService.instance.startAdvertising();
      debugPrint('✅ ble.start OK  → connected=${BleService.instance.connected} msg=${BleService.instance.message}');
    } catch (e) {
      debugPrint('❌ ble.start FAILED: $e');
    }
    try {
      await HidService.instance.register();
      debugPrint('✅ hid.register OK');
    } catch (e) {
      debugPrint('❌ hid.register FAILED: $e');
    }
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      backgroundColor: const Color(0xFF0D0F13),
      appBar: AppBar(
        backgroundColor: const Color(0xFF0D0F13),
        elevation: 0,
        titleSpacing: 12,
        title: const _LogoText(),
        actions: [
          // HID 开关（默认开）
          _HidToggle(),
          const _AirMouseToggle(),
          const SizedBox(width: 4),
          const _StatusChips(),
          IconButton(
            tooltip: '设置',
            icon: const Icon(Icons.settings_outlined),
            onPressed: () => Navigator.of(context).push(
              MaterialPageRoute(builder: (_) => const SettingsPage()),
            ),
          ),
        ],
      ),
      body: SafeArea(
        child: Padding(
          padding: const EdgeInsets.fromLTRB(14, 4, 14, 10),
          child: Column(
            children: [
              // 触控板（高度可用下方拖动手柄调节）
              Expanded(
                flex: _topFlex,
                child: Stack(
                  children: const [
                    Positioned.fill(child: Touchpad()),
                    Positioned(right: 10, top: 10, child: _AirArrow()),
                  ],
                ),
              ),
              const SizedBox(height: 6),
              _SplitHandle(
                onDrag: (dy) => setState(() {
                  _topFlex = (_topFlex + dy * 2).round().clamp(20, 460);
                }),
              ),
              const ControlCluster(),
              // 按键区与底部输入栏的间距：原 10 → 40（增加 3 倍）
              const SizedBox(height: 40),
              const ChatInputBar(),
              const SizedBox(height: 6),
              _ModeHint(),
            ],
          ),
        ),
      ),
    );
  }
}

/// 顶栏品牌字：sz + Vox(品牌绿) + Tap
class _LogoText extends StatelessWidget {
  const _LogoText();

  @override
  Widget build(BuildContext context) {
    const base = TextStyle(
      fontSize: 16,
      fontWeight: FontWeight.w700,
      letterSpacing: 0.2,
      color: Color(0xFFE4E9F2),
    );
    return const Text.rich(
      TextSpan(
        children: [
          TextSpan(text: 'sz', style: base),
          TextSpan(
            text: 'Vox',
            style: TextStyle(
              fontSize: 16,
              fontWeight: FontWeight.w800,
              letterSpacing: 0.2,
              color: Color(0xFF26B36B),
            ),
          ),
          TextSpan(text: 'Tap', style: base),
        ],
      ),
      maxLines: 1,
      softWrap: false,
      overflow: TextOverflow.fade,
    );
  }
}

/// 可拖动分割线：上下拖动改变触控板与控制区的高度比例
class _SplitHandle extends StatelessWidget {
  const _SplitHandle({required this.onDrag});

  final void Function(double dy) onDrag;

  @override
  Widget build(BuildContext context) {
    return GestureDetector(
      behavior: HitTestBehavior.opaque,
      onVerticalDragUpdate: (d) => onDrag(d.delta.dy),
      child: SizedBox(
        height: 22,
        child: Center(
          child: Container(
            width: 46,
            height: 4,
            decoration: BoxDecoration(
              color: const Color(0xFF2C323D),
              borderRadius: BorderRadius.circular(2),
            ),
          ),
        ),
      ),
    );
  }
}

class _HidToggle extends StatelessWidget {
  const _HidToggle();

  @override
  Widget build(BuildContext context) {
    final hid = HidService.instance;
    return AnimatedBuilder(
      animation: hid,
      builder: (context, _) {
        final on = hid.enabled;
        final color = on ? const Color(0xFF26B36B) : const Color(0xFF5E6675);
        // 鼠标图标已在胶囊内，文字只留 HID：整块读作「鼠标 + HID」，点一下就是开关
        final label = !on
            ? 'HID 关'
            : hid.channel == 'bt'
                ? 'HID 蓝牙'
                : hid.channel == 'tcp'
                    ? 'HID'
                    : 'HID 待连';
        return GestureDetector(
          onTap: () => hid.setEnabled(!on),
          child: Container(
            margin: const EdgeInsets.only(right: 2),
            padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 4),
            decoration: BoxDecoration(
              color: on
                  ? const Color(0xFF26B36B).withValues(alpha: 0.18)
                  : const Color(0xFF171B22),
              borderRadius: BorderRadius.circular(20),
              border: Border.all(
                color: on ? const Color(0xFF26B36B) : const Color(0xFF2A2F3A),
              ),
            ),
            child: Row(
              mainAxisSize: MainAxisSize.min,
              children: [
                Icon(Icons.mouse_outlined, size: 12, color: color),
                const SizedBox(width: 3),
                Text(
                  label,
                  style: TextStyle(
                    fontSize: 11,
                    fontWeight: FontWeight.w700,
                    color: color,
                  ),
                ),
              ],
            ),
          ),
        );
      },
    );
  }
}

class _StatusChips extends StatelessWidget {
  const _StatusChips();

  @override
  Widget build(BuildContext context) {
    final ble = BleService.instance;
    final hid = HidService.instance;
    final tcp = TransportService.instance;
    return AnimatedBuilder(
      animation: Listenable.merge([ble, hid, tcp]),
      builder: (context, _) {
        final error = tcp.tcpError;
        final anyConnected = hid.ready || ble.connected || tcp.tcpConnected;
        final color = error != null
            ? const Color(0xFFE85D5D)
            : (anyConnected ? const Color(0xFF26B36B) : const Color(0xFF6E7686));
        final label = error != null
            ? '配对失败'
            : !anyConnected
                ? '未连接'
                : tcp.tcpConnected
                    ? (tcp.tcpMode ?? 'TCP 已连')
                    : (hid.channel == 'bt' ? 'HID 已连' : '已连接');
        final detail = error ??
            'BLE=${ble.connected} · HID=${hid.channel} · TCP=${tcp.tcpConnected}'
                '${tcp.tcpAddress == null ? '' : ' (${tcp.tcpAddress})'}';
        return Row(
          children: [
            Tooltip(
              message: detail,
              child: Container(
                padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 5),
                decoration: BoxDecoration(
                  color: anyConnected || error != null
                      ? color.withValues(alpha: 0.18)
                      : const Color(0xFF171B22),
                  borderRadius: BorderRadius.circular(20),
                  border: Border.all(color: color),
                ),
                child: Row(
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    Icon(Icons.computer, size: 12, color: color),
                    const SizedBox(width: 5),
                    Text(
                      label,
                      style: TextStyle(
                        fontSize: 11,
                        fontWeight: FontWeight.w700,
                        color: color,
                      ),
                    ),
                  ],
                ),
              ),
            ),
          ],
        );
      },
    );
  }
}

/// 飞鼠开关：点亮后手机倾斜即可移动电脑光标
class _AirMouseToggle extends StatelessWidget {
  const _AirMouseToggle();

  @override
  Widget build(BuildContext context) {
    final air = AirMouse.instance;
    return AnimatedBuilder(
      animation: air,
      builder: (context, _) {
        final on = air.active;
        return GestureDetector(
          onTap: air.toggle,
          child: Container(
            margin: const EdgeInsets.symmetric(horizontal: 2),
            padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 5),
            decoration: BoxDecoration(
              color: on
                  ? const Color(0xFF2D6BFF).withValues(alpha: 0.20)
                  : const Color(0xFF171B22),
              borderRadius: BorderRadius.circular(20),
              border: Border.all(
                color: on ? const Color(0xFF2D6BFF) : const Color(0xFF2A2F3A),
              ),
            ),
            child: Row(
              mainAxisSize: MainAxisSize.min,
              children: [
                Icon(Icons.air_rounded,
                    size: 14,
                    color: on ? const Color(0xFF7FA6FF) : const Color(0xFF6E7686)),
                const SizedBox(width: 4),
                Text(
                  '飞鼠',
                  style: TextStyle(
                    fontSize: 11,
                    fontWeight: FontWeight.w700,
                    color: on ? const Color(0xFF7FA6FF) : const Color(0xFF6E7686),
                  ),
                ),
              ],
            ),
          ),
        );
      },
    );
  }
}

/// 飞鼠开启时在触控板右上角显示的可配置箭头（颜色/大小来自设置）
class _AirArrow extends StatelessWidget {
  const _AirArrow();

  @override
  Widget build(BuildContext context) {
    final air = AirMouse.instance;
    final st = AppSettings.instance;
    return AnimatedBuilder(
      animation: Listenable.merge([air, st]),
      builder: (context, _) {
        if (!air.active) return const SizedBox.shrink();
        return Transform.rotate(
          angle: -math.pi / 4,
          child: Icon(
            Icons.navigation_rounded,
            size: st.airArrowSize,
            color: Color(st.airArrowColor),
          ),
        );
      },
    );
  }
}

class _ModeHint extends StatelessWidget {
  @override
  Widget build(BuildContext context) {
    final audio = AudioService.instance;
    return AnimatedBuilder(
      animation: audio,
      builder: (context, _) {
        return Text(
          '${audio.mode.title} · ${audio.opusSupported ? "Opus 20ms" : "PCM 兜底"}',
          style: const TextStyle(fontSize: 11, color: Color(0xFF5E6675)),
        );
      },
    );
  }
}

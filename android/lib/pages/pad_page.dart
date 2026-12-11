import 'dart:math' as math;

import 'package:material_ui/material_ui.dart';

import '../services/air_mouse.dart';
import '../services/app_settings.dart';
import '../services/audio_service.dart';
import '../services/ble_service.dart';
import '../services/cursor_link.dart';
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
          const _ModeToggle(),
          const _AirMouseToggle(),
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
                    Positioned(right: 10, top: 10, child: _CursorMap()),
                    Positioned(left: 10, top: 10, child: _AirHint()),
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
              // 底栏（原型顺序）：未连接胶囊 | HID | 模式 3 · ...
              Row(
                mainAxisAlignment: MainAxisAlignment.center,
                children: [
                  const _StatusChips(),
                  SizedBox(width: 8),
                  const _HidChip(),
                  const SizedBox(width: 8),
                  Flexible(child: _ModeHint()),
                ],
              ),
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

class _ModeToggle extends StatelessWidget {
  const _ModeToggle();

  @override
  Widget build(BuildContext context) {
    final air = AirMouse.instance;
    final hid = HidService.instance;
    return AnimatedBuilder(
      animation: Listenable.merge([air, hid]),
      builder: (context, _) {
        // 原型顶栏是「模式切换」：触控 / 飞鼠，而不是 HID 开关。
        // 点一下回到触控（关飞鼠）；长按才切 HID 总开关，避免占一个胶囊。
        final on = !air.active;
        final color = on
            ? const Color(0xFF26B36B)
            : const Color(0xFF6E7686);
        final label = hid.enabled ? '触控' : '触控关';
        return GestureDetector(
          onTap: () {
            if (air.active) air.stop();
          },
          onLongPress: () => hid.setEnabled(!hid.enabled),
          child: Container(
            margin: const EdgeInsets.only(right: 2),
            padding: const EdgeInsets.symmetric(horizontal: 11, vertical: 4),
            decoration: BoxDecoration(
              color: on
                  ? const Color(0xFF26B36B).withValues(alpha: 0.12)
                  : const Color(0xFF171B22),
              borderRadius: BorderRadius.circular(14),
              border: Border.all(color: on ? color : const Color(0xFF2A2F3A)),
            ),
            child: Text(
              label,
              style: TextStyle(fontSize: 11, fontWeight: FontWeight.w600, color: color),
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
                    Container(
                      width: 6,
                      height: 6,
                      decoration: BoxDecoration(
                        color: color,
                        shape: BoxShape.circle,
                      ),
                    ),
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
    final hid = HidService.instance;
    return AnimatedBuilder(
      animation: Listenable.merge([air, hid]),
      builder: (context, _) {
        // 链路断了飞鼠就是死的（TransportService 会主动 stop），
        // 这里再兜一层：没有输入通道时不让胶囊保持高亮。
        final linked = hid.channel != 'none';
        final on = air.active && linked;
        return GestureDetector(
          onTap: air.toggle,
          // 长按 = 一键回中（光标卡在边上 / 找不到时的兜底）。
          // 注意：这里不能再套 Tooltip——它默认 triggerMode=longPress，内部
          // LongPressGestureRecognizer 会先进手势竞技场并胜出，长按只弹气泡，
          // recenter 永远不触发（真机踩过）。
          onLongPress: () => CursorLink.instance.recenter(),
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
                    color:
                        on ? const Color(0xFF7FA6FF) : const Color(0xFF6E7686)),
                const SizedBox(width: 4),
                Text(
                  '飞鼠',
                  style: TextStyle(
                    fontSize: 11,
                    fontWeight: FontWeight.w700,
                    color: on
                        ? const Color(0xFF7FA6FF)
                        : const Color(0xFF6E7686),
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

/// 飞鼠开启时在触控板右上角显示电脑光标的位置（USB / Wi-Fi 通道）。
///
/// 纯蓝牙 HID 拿不到光标坐标，这时退回原来的方向箭头——至少还能看出飞鼠开着。
class _CursorMap extends StatelessWidget {
  const _CursorMap();

  static const _w = 76.0;
  static const _h = 46.0;
  static const _dot = 8.0;

  @override
  Widget build(BuildContext context) {
    final air = AirMouse.instance;
    final link = CursorLink.instance;
    final st = AppSettings.instance;
    return AnimatedBuilder(
      animation: Listenable.merge([air, link, st]),
      builder: (context, _) {
        if (!air.active) return const SizedBox.shrink();
        if (!link.live) {
          return Transform.rotate(
            angle: -math.pi / 4,
            child: Icon(
              Icons.navigation_rounded,
              size: st.airArrowSize,
              color: Color(st.airArrowColor),
            ),
          );
        }
        final edge = link.atEdge;
        final tint = edge ? const Color(0xFFF0A020) : const Color(0xFF2A2F3A);
        final dotColor = Color(st.airArrowColor);
        return Container(
          width: _w,
          height: _h,
          decoration: BoxDecoration(
            color: const Color(0xFF0B0D11).withValues(alpha: 0.78),
            borderRadius: BorderRadius.circular(9),
            border: Border.all(color: tint, width: edge ? 1.4 : 1),
          ),
          child: Stack(
            children: [
              // 中心十字，方便判断「光标是不是在屏幕中央」
              Center(
                child: Container(
                  width: 12,
                  height: 1,
                  color: const Color(0xFF2A2F3A),
                ),
              ),
              Center(
                child: Container(
                  width: 1,
                  height: 10,
                  color: const Color(0xFF2A2F3A),
                ),
              ),
              Positioned(
                left: (link.nx * (_w - _dot)).clamp(0.0, _w - _dot),
                top: (link.ny * (_h - _dot)).clamp(0.0, _h - _dot),
                child: Container(
                  width: _dot,
                  height: _dot,
                  decoration: BoxDecoration(
                    color: dotColor,
                    shape: BoxShape.circle,
                    boxShadow: [
                      BoxShadow(
                        color: dotColor.withValues(alpha: 0.55),
                        blurRadius: 6,
                      ),
                    ],
                  ),
                ),
              ),
            ],
          ),
        );
      },
    );
  }
}

/// 飞鼠状态提示（卡边 / 回中结果），2 秒后自动消失
class _AirHint extends StatelessWidget {
  const _AirHint();

  @override
  Widget build(BuildContext context) {
    final link = CursorLink.instance;
    return AnimatedBuilder(
      animation: link,
      builder: (context, _) {
        final text = link.hint;
        if (text == null || !AirMouse.instance.active) {
          return const SizedBox.shrink();
        }
        return Container(
          padding: const EdgeInsets.symmetric(horizontal: 9, vertical: 5),
          decoration: BoxDecoration(
            color: const Color(0xFF1A1206).withValues(alpha: 0.9),
            borderRadius: BorderRadius.circular(8),
            border: Border.all(color: const Color(0xFF6B4A12)),
          ),
          child: Row(
            mainAxisSize: MainAxisSize.min,
            children: [
              const Icon(Icons.info_outline_rounded,
                  size: 12, color: Color(0xFFF0A020)),
              const SizedBox(width: 5),
              Text(
                text,
                style: const TextStyle(fontSize: 11, color: Color(0xFFE8C88A)),
              ),
            ],
          ),
        );
      },
    );
  }
}

/// 底栏 HID 标签：原型里它是独立一段，不参与连接状态胶囊。
class _HidChip extends StatelessWidget {
  const _HidChip();

  @override
  Widget build(BuildContext context) {
    final hid = HidService.instance;
    return AnimatedBuilder(
      animation: hid,
      builder: (context, _) {
        final on = hid.enabled;
        return Text(
          'HID',
          style: TextStyle(
            fontSize: 11,
            fontWeight: FontWeight.w600,
            color: on ? const Color(0xFF8B94A3) : const Color(0xFF5E6675),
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
    final tcp = TransportService.instance;
    return AnimatedBuilder(
      animation: Listenable.merge([audio, tcp]),
      builder: (context, _) {
        // 帧长是编码参数（Opus 20ms），延迟是实测的端到端时延：
        // 采集一帧 + 半程网络 RTT（ping/pong 测出来）+ 电脑端解码注入约 2ms。
        final lat = tcp.latencyMs;
        final latText = lat == null ? '延迟 --' : '延迟 $lat ms';
        return Text(
          '模式 3 · 音频流直传 · 20ms · $latText',
          maxLines: 1,
          overflow: TextOverflow.ellipsis,
          style: const TextStyle(fontSize: 11, color: Color(0xFF5E6675)),
        );
      },
    );
  }
}

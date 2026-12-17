import 'package:material_ui/material_ui.dart';

import '../services/air_mouse.dart';
import '../services/app_settings.dart';
import '../services/ble_service.dart';
import '../services/debug_log.dart';
import '../services/hid_service.dart';
import '../services/input_mode.dart';
import '../services/transport_service.dart';

/// App 内 Debug 模式浮层：连接通道、HID/BLE/飞鼠状态与最近几条调试日志。
class DebugHud extends StatelessWidget {
  const DebugHud({super.key, this.maxLines = 3});

  final int maxLines;

  @override
  Widget build(BuildContext context) {
    final t = TransportService.instance;
    final hid = HidService.instance;
    final ble = BleService.instance;
    return AnimatedBuilder(
      animation: Listenable.merge(
          [t, hid, ble, AirMouse.instance, AppSettings.instance, DebugLog.instance,
           InputModeController.instance]),
      builder: (context, _) {
        final lines = DebugLog.instance.lines;
        final tail = lines.length <= maxLines
            ? lines
            : lines.sublist(lines.length - maxLines);
        final air = AirMouse.instance;
        return Container(
          width: double.infinity,
          padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 5),
          decoration: BoxDecoration(
            color: const Color(0xFF11141A).withValues(alpha: 0.92),
            borderRadius: BorderRadius.circular(8),
            border: Border.all(color: const Color(0xFF2A2F3A)),
          ),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            mainAxisSize: MainAxisSize.min,
            children: [
              Text(
                'DEBUG  TCP=${t.tcpConnected ? '${t.tcpAddress ?? ''}:${t.tcpPort}' : 'off'}'
                '  HID=${hid.channel}(${hid.statusText})'
                '  BLE=${ble.state.name}/${ble.connected}'
                '  飞鼠=${InputModeController.instance.mode == InputMode.airmouse ? (air.armed ? 'armed' : 'on') : 'off'}'
                '  模式=${AppSettings.instance.platformMode}',
                style: const TextStyle(
                  fontSize: 9.5,
                  height: 1.3,
                  fontFamily: 'monospace',
                  color: Color(0xFF8FD1A8),
                ),
              ),
              if (tail.isNotEmpty)
                Text(
                  tail.join('\n'),
                  maxLines: maxLines,
                  overflow: TextOverflow.ellipsis,
                  style: const TextStyle(
                    fontSize: 9,
                    height: 1.3,
                    fontFamily: 'monospace',
                    color: Color(0xFF8B94A3),
                  ),
                ),
            ],
          ),
        );
      },
    );
  }
}

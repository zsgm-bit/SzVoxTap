import 'package:material_ui/material_ui.dart';

import '../main.dart';
import '../services/app_settings.dart';
import '../services/audio_service.dart';
import '../services/ble_service.dart';
import '../services/hid_service.dart';
import '../services/native_bridge.dart';
import '../services/transport_service.dart';
import 'qr_scan_page.dart';

/// 设置页：连接 / 语音 / 手势 / 设备 / 关于，分组卡片式布局。
class SettingsPage extends StatefulWidget {
  const SettingsPage({super.key});

  @override
  State<SettingsPage> createState() => _SettingsPageState();
}

class _SettingsPageState extends State<SettingsPage> {
  final _transport = TransportService.instance;
  final _settings = AppSettings.instance;
  final _portController = TextEditingController();
  final _codeController = TextEditingController();

  @override
  void initState() {
    super.initState();
    _transport.addListener(_onChanged);
    _portController.text = _transport.tcpPort.toString();
    _codeController.text = '';
  }

  Future<void> _disconnect() async {
    await _transport.stopTcp();
    if (!mounted) return;
    ScaffoldMessenger.of(context).showSnackBar(
      const SnackBar(content: Text('已断开电脑连接'),
          backgroundColor: Color(0xFF00B578)),
    );
  }

  void _onChanged() {
    if (mounted) setState(() {});
  }

  @override
  void dispose() {
    _transport.removeListener(_onChanged);
    _portController.dispose();
    _codeController.dispose();
    super.dispose();
  }

  Future<void> _scan() async {
    final code = await Navigator.of(context)
        .push<String>(MaterialPageRoute(builder: (_) => const QrScanPage()));
    if (code == null || !mounted) return;
    _codeController.text = code;
    setState(() {});
    ScaffoldMessenger.of(context).showSnackBar(
      const SnackBar(
        content: Text('已连接电脑'),
        backgroundColor: Color(0xFF00B578),
      ),
    );
  }

  Future<void> _connectByCode() async {
    final code = _codeController.text.trim();
    if (code.isEmpty) {
      ScaffoldMessenger.of(context).showSnackBar(
        const SnackBar(content: Text('先粘贴或扫描连接码')),
      );
      return;
    }
    final ok = await _transport.connectAndWait(code);
    if (!mounted) return;
    setState(() {});
    ScaffoldMessenger.of(context).showSnackBar(
      SnackBar(
        content: Text(ok ? '已连接电脑' : '连接失败：确认电脑端已启动，且在同一网络'),
        backgroundColor: ok ? const Color(0xFF00B578) : const Color(0xFFE85D5D),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final ble = BleService.instance;
    final hid = HidService.instance;
    final audio = AudioService.instance;

    return Scaffold(
      backgroundColor: const Color(0xFF0D0F13),
      appBar: AppBar(
        backgroundColor: const Color(0xFF0D0F13),
        elevation: 0,
        title: const Text('设置', style: TextStyle(fontSize: 17)),
      ),
      body: ListView(
        padding: const EdgeInsets.fromLTRB(16, 4, 16, 28),
        children: [
          const _SectionTitle('连接状态', icon: Icons.link_rounded),
          _Card(
            child: AnimatedBuilder(
              animation: Listenable.merge([_transport, hid, ble]),
              builder: (context, _) {
                final error = _transport.tcpError;
                final connected = _transport.tcpConnected ||
                    ble.connected || hid.hostConnected;
                final color = error != null
                    ? const Color(0xFFE85D5D)
                    : (connected ? const Color(0xFF00B578) : const Color(0xFF6E7686));
                final title = error ??
                    (!connected
                        ? '当前未连接电脑'
                        : _transport.tcpAddress != null
                            ? '${_transport.tcpMode ?? 'TCP'} · ${_transport.tcpAddress}'
                            : (hid.hostConnected ? '蓝牙 HID 已连接' : 'BLE 已连接'));
                return Column(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    Row(
                      children: [
                        Container(
                          width: 10, height: 10,
                          decoration: BoxDecoration(
                            color: color, shape: BoxShape.circle,
                            boxShadow: [BoxShadow(
                              color: color.withValues(alpha: 0.45),
                              blurRadius: 10)],
                          ),
                        ),
                        const SizedBox(width: 10),
                        Expanded(
                          child: Text(title,
                              style: TextStyle(
                                  fontSize: 13, fontWeight: FontWeight.w600,
                                  color: color)),
                        ),
                        if (connected)
                          SizedBox(
                            height: 32,
                            child: OutlinedButton(
                              onPressed: _disconnect,
                              child: const Text('断开'),
                            ),
                          ),
                      ],
                    ),
                    const _Hint('状态每 0.7 秒从原生层同步，扫码/重连后即时刷新。'),
                  ],
                );
              },
            ),
          ),
          const _SectionTitle('连接方式', icon: Icons.wifi_rounded),
          _Card(
            child: AnimatedBuilder(
              animation: Listenable.merge([ble, _transport]),
              builder: (context, _) => Column(
                children: [
                  Row(
                    children: [
                      Expanded(
                        child: _TransportCard(
                          active: _transport.transport == Transport.ble,
                          icon: Icons.bluetooth,
                          title: '蓝牙 BLE',
                          subtitle: 'HID + BLE GATT',
                          accent: const Color(0xFF2D6BFF),
                          onTap: () async {
                            await _transport.select(Transport.ble);
                            setState(() {});
                          },
                        ),
                      ),
                      const SizedBox(width: 12),
                      Expanded(
                        child: _TransportCard(
                          active: _transport.transport == Transport.tcp,
                          icon: Icons.wifi_tethering,
                          title: 'IP 直连',
                          subtitle: 'WiFi / USB / 公网',
                          accent: const Color(0xFF00B578),
                          onTap: () async {
                            await _transport.select(Transport.tcp);
                            await Future.delayed(
                                const Duration(milliseconds: 300));
                            if (mounted) setState(() {});
                          },
                        ),
                      ),
                    ],
                  ),
                  if (_transport.transport == Transport.tcp) _tcpPanel(),
                ],
              ),
            ),
          ),

          const _SectionTitle('语音输入', icon: Icons.mic_none_rounded),
          _Card(
            child: AnimatedBuilder(
              animation: audio,
              builder: (context, _) => Column(
                children: [
                  for (final mode in VoiceMode.values)
                    _RadioRow(
                      selected: audio.mode == mode,
                      enabled: mode.available,
                      title: mode.title,
                      subtitle: mode.available
                          ? mode.description
                          : '${mode.description}（即将支持）',
                      onTap: mode.available ? () => audio.setMode(mode) : null,
                    ),
                  const _Hint('模式 3 下手机只负责采集与 Opus 编码，'
                      '识别、整理与注入全部在电脑端完成。'),
                ],
              ),
            ),
          ),

          const _SectionTitle('手势与指针', icon: Icons.pan_tool_alt_rounded),
          _Card(
            child: AnimatedBuilder(
              animation: Listenable.merge([hid, _settings]),
              builder: (context, _) => Column(
                children: [
                  _SliderRow(
                    label: '指针速度',
                    value: hid.pointerSensitivity,
                    min: 0.3,
                    max: 3.0,
                    display: '${hid.pointerSensitivity.toStringAsFixed(1)}x',
                    onChanged: hid.setSensitivity,
                  ),
                  _SliderRow(
                    label: '长按右键',
                    value: _settings.longPressMs / 1000.0,
                    min: 0.5,
                    max: 5.0,
                    display: '${(_settings.longPressMs / 1000.0).toStringAsFixed(1)}s',
                    onChanged: (v) =>
                        _settings.setLongPressMs((v * 1000).round()),
                  ),
                  _ChoiceRow(
                    label: '长按动作',
                    value: _settings.longPressAction,
                    options: const [
                      ('right', '右键'),
                      ('middle', '中键'),
                      ('off', '关闭'),
                    ],
                    onChanged: _settings.setLongPressAction,
                  ),
                  _ChoiceRow(
                    label: '双指轻点',
                    value: _settings.twoFingerClick,
                    options: const [
                      ('off', '关闭'),
                      ('middle', '中键'),
                      ('right', '右键'),
                    ],
                    onChanged: _settings.setTwoFingerClick,
                  ),
                  _ChoiceRow(
                    label: '三指轻点',
                    value: _settings.threeFingerClick,
                    options: const [
                      ('off', '关闭'),
                      ('middle', '中键'),
                    ],
                    onChanged: _settings.setThreeFingerClick,
                  ),
                  const _Hint('单指轻点＝左键，单指按住不动＝长按动作，双指滑动＝滚轮。'
                      '双指/三指轻点默认关闭：MIUI 的「双指识屏」「三指截屏」'
                      '会在系统层抢先吃掉触摸事件，App 内改判定也抢不回来。'
                      '需要中键/右键时用触控板下方的三键条，那条路径不经过系统手势。'),
                  const _Hint('若确实想用手势：系统设置 → 更多设置 → 快捷手势，'
                      '关掉「三指截屏」；设置 → 特色功能 → 关闭「传送门/识屏」。'),
                ],
              ),
            ),
          ),

          const _SectionTitle('飞鼠', icon: Icons.air_rounded),
          _Card(
            child: AnimatedBuilder(
              animation: _settings,
              builder: (context, _) => Column(
                children: [
                  _SliderRow(
                    label: '灵敏度',
                    value: _settings.airSensitivity,
                    min: 1.0, max: 6.0,
                    display: '${_settings.airSensitivity.toStringAsFixed(1)}x',
                    onChanged: _settings.setAirSensitivity,
                  ),
                  _SliderRow(
                    label: '平滑',
                    value: _settings.airSmoothing,
                    min: 0.0, max: 0.9,
                    display: _settings.airSmoothing.toStringAsFixed(2),
                    onChanged: _settings.setAirSmoothing,
                  ),
                  _SwitchRow(
                    label: '上下反向',
                    value: _settings.airInvertY,
                    onChanged: _settings.setAirInvertY,
                  ),
                  _ColorRow(
                    label: '箭头颜色',
                    color: Color(_settings.airArrowColor),
                    onPick: (c) => _settings.setAirArrow(
                      c.toARGB32(), _settings.airArrowSize),
                  ),
                  const _Hint('参考 GitHub Siddz-17/AirMouse：动态零偏 + 连续死区 + '
                      '自适应平滑 + 弹道曲线，转手腕即可在全屏范围移动光标。'),
                ],
              ),
            ),
          ),
          const _SectionTitle('设备状态', icon: Icons.memory_rounded),
          _Card(
            child: AnimatedBuilder(
              animation: Listenable.merge([ble, hid]),
              builder: (context, _) => Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  _InfoRow(label: 'BLE', value: ble.message),
                  _InfoRow(label: 'HID', value: hid.message),
                  const SizedBox(height: 10),
                  Row(
                    children: [
                      Expanded(
                        child: OutlinedButton(
                          onPressed: () => NativeBridge.instance
                              .invoke<void>('system.bluetooth')
                              .catchError((_) {}),
                          child: const Text('打开系统蓝牙'),
                        ),
                      ),
                      const SizedBox(width: 10),
                      Expanded(
                        child: OutlinedButton(
                          onPressed: () => NativeBridge.instance
                              .hidRegister()
                              .catchError((_) => false),
                          child: const Text('注册 HID'),
                        ),
                      ),
                    ],
                  ),
                  const _Hint('首次使用：先在系统蓝牙里与电脑配对一次'
                      '（电脑出现「输入设备」即成功），再回到 App 注册 HID。'),
                ],
              ),
            ),
          ),

          const _SectionTitle('关于', icon: Icons.info_outline_rounded),
          _Card(
            child: Column(
              children: [
                _InfoRow(label: '产品', value: 'szVoxTap'),
                _InfoRow(label: '版本', value: appVersion),
                _InfoRow(label: '协议', value: 'VX v1'),
                _InfoRow(label: '电脑端', value: 'voxtap-win（CLI / PyQt）'),
              ],
            ),
          ),
        ],
      ),
    );
  }

  /// IP 直连详情：状态、端口、连接码、扫码、连接
  Widget _tcpPanel() {
    return Container(
      margin: const EdgeInsets.only(top: 12),
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        color: const Color(0xFF0D0F13),
        borderRadius: BorderRadius.circular(10),
        border: Border.all(color: const Color(0xFF23272F)),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              Container(
                width: 8,
                height: 8,
                decoration: BoxDecoration(
                  color: _transport.tcpConnected
                      ? const Color(0xFF00B578)
                      : const Color(0xFF5E6675),
                  shape: BoxShape.circle,
                ),
              ),
              const SizedBox(width: 8),
              Text(
                _transport.tcpConnected ? 'TCP 已连接' : 'TCP 未连接',
                style: const TextStyle(fontSize: 13, color: Color(0xFFD5DBE5)),
              ),
              const Spacer(),
              if (_transport.tcpConnected && _transport.tcpMode != null)
                _Tag(text: _transport.tcpMode!),
            ],
          ),
          const SizedBox(height: 10),
          Row(
            children: [
              const _FieldLabel('端口'),
              const SizedBox(width: 6),
              SizedBox(
                width: 80,
                height: 34,
                child: TextField(
                  controller: _portController,
                  textAlignVertical: TextAlignVertical.center,
                  style: const TextStyle(fontSize: 13, color: Color(0xFFD5DBE5)),
                  decoration: _inputDeco(hint: '5005'),
                  onSubmitted: (v) {
                    final p = int.tryParse(v);
                    if (p == null || p < 1024 || p > 65535) return;
                    _transport.setTcpPort(p);
                  },
                ),
              ),
              const SizedBox(width: 8),
              const Text('1024-65535',
                  style: TextStyle(fontSize: 10, color: Color(0xFF5E6675))),
            ],
          ),
          const SizedBox(height: 10),
          Row(
            children: [
              const _FieldLabel('连接码'),
              const SizedBox(width: 6),
              Expanded(
                child: SizedBox(
                  height: 34,
                  child: TextField(
                    controller: _codeController,
                    style: const TextStyle(fontSize: 12, color: Color(0xFFD5DBE5)),
                    decoration: _inputDeco(hint: 'szvoxtap://connect?host=...'),
                  ),
                ),
              ),
              const SizedBox(width: 4),
              SizedBox(
                height: 34,
                width: 36,
                child: IconButton(
                  padding: EdgeInsets.zero,
                  tooltip: '扫码连接',
                  icon: const Icon(Icons.qr_code_scanner,
                      size: 20, color: Color(0xFF00B578)),
                  onPressed: _scan,
                ),
              ),
              const SizedBox(width: 4),
              SizedBox(
                height: 34,
                child: ElevatedButton(
                  style: ElevatedButton.styleFrom(
                    backgroundColor: const Color(0xFF00B578),
                    foregroundColor: Colors.white,
                    shape: RoundedRectangleBorder(
                        borderRadius: BorderRadius.circular(6)),
                    padding: const EdgeInsets.symmetric(horizontal: 12),
                    textStyle: const TextStyle(
                        fontSize: 12, fontWeight: FontWeight.w600),
                  ),
                  onPressed: _connectByCode,
                  child: const Text('连接'),
                ),
              ),
            ],
          ),
          const _Hint('电脑端启动 voxtap-win 后，终端/窗口里会显示连接码或二维码；'
              '扫码即可直连。USB 直连请用「USB 连接码」那一条。'),
          if (_transport.tcpAddress != null) ...[
            const SizedBox(height: 8),
            Row(
              children: [
                const _FieldLabel('远端'),
                const SizedBox(width: 6),
                SelectableText(
                  _transport.tcpAddress!,
                  style: const TextStyle(
                      fontSize: 13,
                      color: Color(0xFF00B578),
                      fontWeight: FontWeight.w600),
                ),
              ],
            ),
          ],
        ],
      ),
    );
  }
}

InputDecoration _inputDeco({String? hint}) {
  final border = OutlineInputBorder(
    borderRadius: BorderRadius.circular(6),
    borderSide: const BorderSide(color: Color(0xFF2A2F3A)),
  );
  return InputDecoration(
    isDense: true,
    contentPadding: const EdgeInsets.symmetric(horizontal: 8),
    hintText: hint,
    hintStyle: const TextStyle(fontSize: 11, color: Color(0xFF4A515E)),
    filled: true,
    fillColor: const Color(0xFF15171C),
    border: border,
    enabledBorder: border,
  );
}

class _SectionTitle extends StatelessWidget {
  const _SectionTitle(this.text, {this.icon});

  final String text;
  final IconData? icon;

  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: const EdgeInsets.fromLTRB(4, 16, 4, 8),
      child: Row(
        children: [
          if (icon != null) ...[
            Icon(icon, size: 15, color: const Color(0xFF6E7686)),
            const SizedBox(width: 7),
          ],
          Text(
            text,
            style: const TextStyle(
              fontSize: 12,
              fontWeight: FontWeight.w700,
              color: Color(0xFF6E7686),
              letterSpacing: 1.1,
            ),
          ),
        ],
      ),
    );
  }
}

class _Card extends StatelessWidget {
  const _Card({required this.child});

  final Widget child;

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        color: const Color(0xFF15171C),
        borderRadius: BorderRadius.circular(12),
        border: Border.all(color: const Color(0xFF23272F)),
      ),
      child: child,
    );
  }
}

class _Hint extends StatelessWidget {
  const _Hint(this.text);

  final String text;

  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: const EdgeInsets.only(top: 8),
      child: Text(
        text,
        style: const TextStyle(fontSize: 11, color: Color(0xFF5E6675), height: 1.5),
      ),
    );
  }
}

class _FieldLabel extends StatelessWidget {
  const _FieldLabel(this.text);

  final String text;

  @override
  Widget build(BuildContext context) {
    return Text(text,
        style: const TextStyle(fontSize: 12, color: Color(0xFF7A8290)));
  }
}

class _Tag extends StatelessWidget {
  const _Tag({required this.text});

  final String text;

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 2),
      decoration: BoxDecoration(
        color: const Color(0xFF00B578).withValues(alpha: 0.2),
        borderRadius: BorderRadius.circular(4),
      ),
      child: Text(text,
          style: const TextStyle(fontSize: 10, color: Color(0xFF00B578))),
    );
  }
}

class _InfoRow extends StatelessWidget {
  const _InfoRow({required this.label, required this.value});

  final String label;
  final String value;

  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 4),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          SizedBox(
            width: 48,
            child: Text(label,
                style: const TextStyle(fontSize: 12, color: Color(0xFF7A8290))),
          ),
          Expanded(
            child: Text(value,
                style: const TextStyle(fontSize: 12, color: Color(0xFFB9C1CE))),
          ),
        ],
      ),
    );
  }
}

class _SliderRow extends StatelessWidget {
  const _SliderRow({
    required this.label,
    required this.value,
    required this.min,
    required this.max,
    required this.onChanged,
    required this.display,
  });

  final String label;
  final double value;
  final double min;
  final double max;
  final ValueChanged<double> onChanged;
  final String display;

  @override
  Widget build(BuildContext context) {
    return Row(
      children: [
        SizedBox(
          width: 66,
          child: Text(label,
              style: const TextStyle(fontSize: 12, color: Color(0xFFB9C1CE))),
        ),
        Expanded(
          child: Slider(
            value: value.clamp(min, max),
            min: min,
            max: max,
            activeColor: const Color(0xFF2D6BFF),
            onChanged: onChanged,
          ),
        ),
        SizedBox(
          width: 44,
          child: Text(display,
              textAlign: TextAlign.right,
              style: const TextStyle(fontSize: 11, color: Color(0xFF7A8290))),
        ),
      ],
    );
  }
}

/// 一行「标签 + 若干互斥选项」的分段选择器（手势映射用）
class _ChoiceRow extends StatelessWidget {
  const _ChoiceRow({
    required this.label,
    required this.value,
    required this.options,
    required this.onChanged,
  });

  final String label;
  final String value;

  /// (取值, 显示文字)
  final List<(String, String)> options;
  final ValueChanged<String> onChanged;

  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 4),
      child: Row(
        children: [
          SizedBox(
            width: 66,
            child: Text(label,
                style: const TextStyle(fontSize: 12, color: Color(0xFFB9C1CE))),
          ),
          Expanded(
            child: Wrap(
              spacing: 6,
              runSpacing: 6,
              children: [
                for (final (key, text) in options)
                  GestureDetector(
                    onTap: () => onChanged(key),
                    child: Container(
                      padding: const EdgeInsets.symmetric(
                          horizontal: 12, vertical: 5),
                      decoration: BoxDecoration(
                        color: value == key
                            ? const Color(0xFF2D6BFF).withValues(alpha: 0.22)
                            : const Color(0xFF0D0F13),
                        borderRadius: BorderRadius.circular(14),
                        border: Border.all(
                          color: value == key
                              ? const Color(0xFF2D6BFF)
                              : const Color(0xFF2A2F3A),
                        ),
                      ),
                      child: Text(
                        text,
                        style: TextStyle(
                          fontSize: 11,
                          fontWeight: FontWeight.w600,
                          color: value == key
                              ? const Color(0xFF9DBBFF)
                              : const Color(0xFF7A8290),
                        ),
                      ),
                    ),
                  ),
              ],
            ),
          ),
        ],
      ),
    );
  }
}

class _RadioRow extends StatelessWidget {
  const _RadioRow({
    required this.selected,
    required this.enabled,
    required this.title,
    required this.subtitle,
    required this.onTap,
  });

  final bool selected;
  final bool enabled;
  final String title;
  final String subtitle;
  final VoidCallback? onTap;

  @override
  Widget build(BuildContext context) {
    return InkWell(
      onTap: onTap,
      borderRadius: BorderRadius.circular(8),
      child: Padding(
        padding: const EdgeInsets.symmetric(vertical: 8, horizontal: 2),
        child: Row(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Icon(
              selected ? Icons.radio_button_checked : Icons.radio_button_unchecked,
              size: 20,
              color: selected ? const Color(0xFF2D6BFF) : const Color(0xFF4A515E),
            ),
            const SizedBox(width: 10),
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(
                    title,
                    style: TextStyle(
                      fontSize: 14,
                      color: enabled
                          ? const Color(0xFFD5DBE5)
                          : const Color(0xFF606775),
                    ),
                  ),
                  const SizedBox(height: 2),
                  Text(
                    subtitle,
                    style: const TextStyle(fontSize: 11, color: Color(0xFF7A8290)),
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

class _TransportCard extends StatelessWidget {
  const _TransportCard({
    required this.active,
    required this.icon,
    required this.title,
    required this.subtitle,
    required this.accent,
    required this.onTap,
  });

  final bool active;
  final IconData icon;
  final String title;
  final String subtitle;
  final Color accent;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    return InkWell(
      onTap: onTap,
      borderRadius: BorderRadius.circular(10),
      child: Container(
        padding: const EdgeInsets.all(12),
        decoration: BoxDecoration(
          color: active
              ? accent.withValues(alpha: 0.15)
              : const Color(0xFF0D0F13),
          borderRadius: BorderRadius.circular(10),
          border: Border.all(
            color: active ? accent : const Color(0xFF23272F),
            width: active ? 2 : 1,
          ),
        ),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Icon(icon, size: 20, color: active ? accent : const Color(0xFF7A8290)),
            const SizedBox(height: 8),
            Text(title,
                style: TextStyle(
                    fontSize: 14,
                    fontWeight: FontWeight.w600,
                    color: active ? const Color(0xFFE4E9F2) : const Color(0xFFB9C1CE))),
            const SizedBox(height: 2),
            Text(subtitle,
                style: const TextStyle(fontSize: 11, color: Color(0xFF6E7686))),
          ],
        ),
      ),
    );
  }
}

class _SwitchRow extends StatelessWidget {
  const _SwitchRow({
    required this.label,
    required this.value,
    required this.onChanged,
  });

  final String label;
  final bool value;
  final ValueChanged<bool> onChanged;

  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 2),
      child: Row(
        children: [
          SizedBox(
            width: 66,
            child: Text(label,
                style: const TextStyle(fontSize: 12, color: Color(0xFFB9C1CE))),
          ),
          const Spacer(),
          Switch(
            value: value,
            activeThumbColor: const Color(0xFF2D6BFF),
            onChanged: onChanged,
          ),
        ],
      ),
    );
  }
}

class _ColorRow extends StatelessWidget {
  const _ColorRow({
    required this.label,
    required this.color,
    required this.onPick,
  });

  final String label;
  final Color color;
  final ValueChanged<Color> onPick;

  static const _palette = <Color>[
    Color(0xFF26B36B), Color(0xFF2D6BFF), Color(0xFF00B578),
    Color(0xFFFFB020), Color(0xFFE85D5D), Color(0xFFB98CFF),
  ];

  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 6),
      child: Row(
        children: [
          SizedBox(
            width: 66,
            child: Text(label,
                style: const TextStyle(fontSize: 12, color: Color(0xFFB9C1CE))),
          ),
          Expanded(
            child: Wrap(
              spacing: 8,
              children: [
                for (final c in _palette)
                  GestureDetector(
                    onTap: () => onPick(c),
                    child: Container(
                      width: 24, height: 24,
                      decoration: BoxDecoration(
                        color: c,
                        shape: BoxShape.circle,
                        border: Border.all(
                          color: c == color ? Colors.white : Colors.transparent,
                          width: 2,
                        ),
                      ),
                    ),
                  ),
              ],
            ),
          ),
        ],
      ),
    );
  }
}

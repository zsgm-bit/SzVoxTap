import 'dart:async';

import 'package:material_ui/material_ui.dart';

import '../main.dart';
import '../services/air_mouse.dart';
import '../services/app_config.dart';
import '../services/app_settings.dart';
import '../services/audio_service.dart';
import '../services/ble_service.dart';
import '../services/cursor_link.dart';
import '../services/debug_log.dart';
import '../services/haptic_service.dart';
import '../services/hid_service.dart';
import '../services/input_mode.dart';
import '../services/lan_discovery.dart';
import '../services/native_bridge.dart';
import '../services/screen_mode.dart';
import '../services/transport_service.dart';
import '../services/updater.dart';
import 'help_page.dart';
import 'qr_scan_page.dart';
import '../widgets/touch_trail.dart';

const double _rowLabelWidth = 84.0;

/// 设置主页：顶部展示连接概览，其余按分类进入二级设置页，
/// 避免所有选项堆在同一个长列表里。
class SettingsPage extends StatefulWidget {
  const SettingsPage({super.key});

  @override
  State<SettingsPage> createState() => _SettingsPageState();
}

class _SettingsPageState extends State<SettingsPage> {
  final _transport = TransportService.instance;
  final _settings = AppSettings.instance;

  @override
  void initState() {
    super.initState();
    // 设置页属于二级页面：期间锁定竖屏并恢复系统栏
    ScreenMode.pushOverlay();
  }

  @override
  void dispose() {
    ScreenMode.popOverlay();
    super.dispose();
  }

  void _open(Widget page) {
    Navigator.of(context).push(MaterialPageRoute(builder: (_) => page));
  }

  Future<void> _disconnect() async {
    await _transport.stopTcp();
    if (!mounted) return;
    ScaffoldMessenger.of(context).showSnackBar(
      const SnackBar(
        content: Text('已断开电脑连接'),
        backgroundColor: Color(0xFF00B578),
      ),
    );
  }

  Future<void> _scan() async {
    final code = await Navigator.of(context)
        .push<String>(MaterialPageRoute(builder: (_) => const QrScanPage()));
    if (code == null || !mounted) return;
    final ok = await _transport.connectAndWait(code, force: true);
    if (!mounted) return;
    ScaffoldMessenger.of(context).showSnackBar(
      SnackBar(
        content: Text(ok ? '已连接电脑' : '连接失败：确认电脑端已启动，且在同一网络'),
        backgroundColor: ok ? const Color(0xFF00B578) : const Color(0xFFE85D5D),
      ),
    );
    // 扫码连接成功后自动切回主页面
    if (ok) Navigator.of(context).popUntil((route) => route.isFirst);
  }

  @override
  Widget build(BuildContext context) {
    final ble = BleService.instance;
    final hid = HidService.instance;
    final audio = AudioService.instance;
    final air = AirMouse.instance;

    return Scaffold(
      backgroundColor: const Color(0xFF0D0F13),
      appBar: AppBar(
        backgroundColor: const Color(0xFF0D0F13),
        elevation: 0,
        title: const Text('设置', style: TextStyle(fontSize: 17)),
        actions: [
          IconButton(
            tooltip: '扫码连接',
            icon: const Icon(Icons.qr_code_scanner),
            onPressed: _scan,
          ),
        ],
      ),
      body: AnimatedBuilder(
        animation: Listenable.merge([
          _transport,
          hid,
          ble,
          audio,
          _settings,
          air,
          InputModeController.instance,
        ]),
        builder: (context, _) {
          final sideKeysOn =
              _settings.leftSideKeys.where((e) => e.enabled).length +
              _settings.rightSideKeys.where((e) => e.enabled).length;
          return ListView(
            padding: const EdgeInsets.fromLTRB(16, 4, 16, 28),
            children: [
              const _SectionTitle('连接', icon: Icons.link_rounded),
              _ConnectionOverviewCard(
                transport: _transport,
                hid: hid,
                ble: ble,
                onDisconnect: _disconnect,
              ),
              const SizedBox(height: 8),
              _Card(
                child: Column(
                  children: [
                    _NavRow(
                      icon: Icons.wifi_rounded,
                      title: '连接与网络',
                      subtitle: '蓝牙 BLE / 网络 Net · 端口与连接码',
                      onTap: () => _open(const ConnectionSettingsPage()),
                    ),
                    const _NavDivider(),
                    _NavRow(
                      icon: Icons.sync_rounded,
                      title: '配置同步',
                      subtitle: '按键映射保存在电脑端，连接后自动拉取',
                      onTap: () => _open(const SyncSettingsPage()),
                    ),
                  ],
                ),
              ),
              const _SectionTitle('操作与交互', icon: Icons.tune_rounded),
              _Card(
                child: Column(
                  children: [
                    _NavRow(
                      icon: Icons.power_settings_new_rounded,
                      title: '启动默认项',
                      subtitle:
                          'HID ${_settings.bootHidEnabled ? '开' : '关'}'
                          ' · 触控 ${_settings.bootTouchpadEnabled ? '开' : '关'}'
                          ' · 飞鼠 ${_settings.bootAirMouseEnabled ? '开' : '关'}',
                      onTap: () => _open(const BootDefaultsSettingsPage()),
                    ),
                    const _NavDivider(),
                    _NavRow(
                      icon: Icons.mic_none_rounded,
                      title: '语音输入',
                      subtitle: audio.mode.title,
                      onTap: () => _open(const VoiceSettingsPage()),
                    ),
                    const _NavDivider(),
                    _NavRow(
                      icon: Icons.pan_tool_alt_rounded,
                      title: '手势与指针',
                      subtitle:
                          '${_settings.touchpadDpi} DPI'
                          ' · 长按 ${_settings.longPressMs}ms'
                          ' · ${_settings.platformMode == 'mac' ? 'MAC' : 'WIN'}',
                      onTap: () => _open(const GestureSettingsPage()),
                    ),
                    const _NavDivider(),
                    _NavRow(
                      icon: Icons.gesture_rounded,
                      title: '多指手势',
                      subtitle: '四指 / 五指动作映射（共 8 项）',
                      onTap: () => _open(const MultiGestureSettingsPage()),
                    ),
                    const _NavDivider(),
                    _NavRow(
                      icon: Icons.fullscreen_rounded,
                      title: 'MAC 全屏触控板',
                      subtitle:
                          '${_settings.macCapsuleVisible ? '显示胶囊' : '隐藏胶囊'}'
                          ' · 透明度 ${(_settings.macCapsuleOpacity * 100).round()}%'
                          ' · 侧键 $sideKeysOn/6',
                      onTap: () => _open(const MacPadSettingsPage()),
                    ),
                    const _NavDivider(),
                    _NavRow(
                      icon: Icons.air_rounded,
                      title: '飞鼠',
                      subtitle:
                          '${InputModeController.instance.mode == InputMode.airmouse ? '已开启' : '已关闭'}'
                          ' · ${_settings.airDpi} DPI',
                      onTap: () => _open(const AirMouseSettingsPage()),
                    ),
                  ],
                ),
              ),
              const _SectionTitle('其它', icon: Icons.more_horiz_rounded),
              _Card(
                child: Column(
                  children: [
                    if (AppConfig.showDebug) ...[
                      _NavRow(
                        icon: Icons.bug_report_outlined,
                        title: '调试',
                        subtitle: _settings.debugMode || _settings.debugForward
                            ? '调试浮层${_settings.debugForward ? ' · 日志转发已开启' : ''}'
                            : '调试浮层与日志已关闭',
                        onTap: () => _open(const DebugSettingsPage()),
                      ),
                      const _NavDivider(),
                    ],
                    _NavRow(
                      icon: Icons.info_outline_rounded,
                      title: '关于',
                      subtitle: 'szVoxTap · 版本 $appVersion',
                      onTap: () => _open(const AboutSettingsPage()),
                    ),
                    const _NavDivider(),
                    _NavRow(
                      icon: Icons.help_outline_rounded,
                      title: '帮助',
                      subtitle: '常见问题与使用说明',
                      onTap: () => _open(const HelpPage()),
                    ),
                  ],
                ),
              ),
            ],
          );
        },
      ),
    );
  }
}

/// 二级页：连接状态、连接方式、扫码与 TCP 连接。
class ConnectionSettingsPage extends StatefulWidget {
  const ConnectionSettingsPage({super.key});

  @override
  State<ConnectionSettingsPage> createState() => _ConnectionSettingsPageState();
}

class _ConnectionSettingsPageState extends State<ConnectionSettingsPage> {
  final _transport = TransportService.instance;
  final _discovery = LanDiscoveryService.instance;
  final _portController = TextEditingController();
  final _codeController = TextEditingController();

  /// USB / Wi-Fi 都走 TCP，这里记住用户点的是哪一个（否则两张卡片会同时高亮）
  final String _tcpPick = 'usb';

  @override
  void initState() {
    super.initState();
    _transport.addListener(_onChanged);
    _discovery.addListener(_onChanged);
    _portController.text = _transport.tcpPort.toString();
    _codeController.text = '';
  }

  void _onChanged() {
    if (mounted) setState(() {});
  }

  @override
  void dispose() {
    _transport.removeListener(_onChanged);
    _discovery.removeListener(_onChanged);
    _portController.dispose();
    _codeController.dispose();
    super.dispose();
  }

  Future<void> _refreshReconnect() async {
    await _discovery.rescan();
    await _transport.manualRefreshReconnect();
    if (!mounted) return;
    ScaffoldMessenger.of(context).showSnackBar(
      const SnackBar(
        content: Text('已刷新局域网设备并立即重连'),
        backgroundColor: Color(0xFF00B578),
      ),
    );
  }

  /// 从局域网发现列表里选择一台电脑连接
  Future<void> _connectHost(DiscoveredHost host) async {
    final ok = await _transport.connectAndWait(host.code, force: true);
    if (!mounted) return;
    setState(() {});
    ScaffoldMessenger.of(context).showSnackBar(
      SnackBar(
        content: Text(ok
            ? '已连接 ${host.name}（${host.address}）'
            : '连接 ${host.name} 失败，可能被电脑端禁用或网络不可达'),
        backgroundColor: ok ? const Color(0xFF00B578) : const Color(0xFFE85D5D),
      ),
    );
  }

  Future<void> _disconnect() async {
    await _transport.stopTcp();
    if (!mounted) return;
    ScaffoldMessenger.of(context).showSnackBar(
      const SnackBar(
        content: Text('已断开电脑连接'),
        backgroundColor: Color(0xFF00B578),
      ),
    );
  }

  Future<void> _scan() async {
    final code = await Navigator.of(context)
        .push<String>(MaterialPageRoute(builder: (_) => const QrScanPage()));
    if (code == null || !mounted) return;
    _codeController.text = code;
    setState(() {});
    // 扫码即连接：沿用粘贴连接码的同一条路径，避免只填框却提示“已连接”。
    final ok = await _connectByCode();
    if (ok && mounted) {
      // 扫码连接成功后自动切回主页面
      Navigator.of(context).popUntil((route) => route.isFirst);
    }
  }

  Future<bool> _connectByCode() async {
    final code = _codeController.text.trim();
    if (code.isEmpty) {
      ScaffoldMessenger.of(context)
          .showSnackBar(const SnackBar(content: Text('先粘贴或扫描连接码')));
      return false;
    }
    final ok = await _transport.connectAndWait(code, force: true);
    if (!mounted) return ok;
    setState(() {});
    ScaffoldMessenger.of(context).showSnackBar(
      SnackBar(
        content: Text(ok ? '已连接电脑' : '连接失败：确认电脑端已启动，且在同一网络'),
        backgroundColor: ok ? const Color(0xFF00B578) : const Color(0xFFE85D5D),
      ),
    );
    return ok;
  }

  @override
  Widget build(BuildContext context) {
    final ble = BleService.instance;
    final hid = HidService.instance;

    return _SubPage(
      title: '连接与网络',
      actions: [
        IconButton(
          tooltip: '扫码连接',
          icon: const Icon(Icons.qr_code_scanner),
          onPressed: _scan,
        ),
      ],
      children: [
        const _SectionTitle('连接状态', icon: Icons.link_rounded),
        _Card(
          child: AnimatedBuilder(
            animation: Listenable.merge([_transport, hid, ble]),
            builder: (context, _) {
              // 真实链路优先级：TCP（USB/Wi-Fi）> 蓝牙 HID > BLE
              final tcpOn = _transport.tcpConnected;
              final usb = tcpOn && (_transport.tcpMode ?? '') == 'usb';
              final btOn =
                  hid.channel == 'bt' || hid.channel == 'ble' || ble.connected;
              final connected = tcpOn || btOn;
              final error = _transport.tcpError;
              final color = error != null
                  ? const Color(0xFFE85D5D)
                  : (connected
                        ? const Color(0xFF00B578)
                        : const Color(0xFF6E7686));
              final title =
                  error ??
                  (!connected
                      ? '当前未连接电脑'
                      : usb
                      ? 'USB 直连 · ${_transport.tcpAddress ?? ''}'
                      : tcpOn
                      ? 'Wi-Fi 直连 · ${_transport.tcpAddress ?? ''}'
                      : hid.channel == 'bt'
                      ? '蓝牙 HID 已连接'
                      : hid.channel == 'ble'
                      ? '蓝牙 BLE 已连接'
                      : '蓝牙 BLE 已连接');
              // 通道/链路明细：合并了原「设备状态」的信息
              final channelText = usb
                  ? 'USB（adb reverse / USB 网络）'
                  : tcpOn
                  ? 'Wi-Fi（同一局域网）'
                  : hid.channel == 'bt'
                  ? '蓝牙 HID'
                  : hid.channel == 'ble'
                  ? '蓝牙 BLE GATT'
                  : btOn
                  ? '蓝牙 BLE'
                  : '无';
              return Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  Row(
                    children: [
                      Container(
                        width: 10,
                        height: 10,
                        decoration: BoxDecoration(
                          color: color,
                          shape: BoxShape.circle,
                          boxShadow: [
                            BoxShadow(
                              color: color.withValues(alpha: 0.45),
                              blurRadius: 10,
                            ),
                          ],
                        ),
                      ),
                      const SizedBox(width: 10),
                      Expanded(
                        child: Text(
                          title,
                          style: TextStyle(
                            fontSize: 13,
                            fontWeight: FontWeight.w600,
                            color: color,
                          ),
                        ),
                      ),
                      SizedBox(
                        height: 32,
                        child: OutlinedButton(
                          onPressed: _refreshReconnect,
                          child: const Text('刷新重连'),
                        ),
                      ),
                      if (connected) ...[
                        const SizedBox(width: 6),
                        SizedBox(
                          height: 32,
                          child: OutlinedButton(
                            onPressed: _disconnect,
                            child: const Text('断开'),
                          ),
                        ),
                      ],
                    ],
                  ),
                  const SizedBox(height: 6),
                  _InfoRow(label: '通道', value: channelText),
                  _InfoRow(label: '输入', value: hid.statusText),
                  _InfoRow(
                    label: 'BLE',
                    value: _transport.bluetoothMode
                        ? ble.message
                        : '未启用（未切到蓝牙模式）',
                  ),
                  if (_transport.bluetoothMode)
                    const Padding(
                      padding: EdgeInsets.only(top: 2, bottom: 2),
                      child: Text(
                        '单次开启：BLE 广播最多 60 秒，断开或超时即停，'
                        '不循环广播、不自动重试；需要时重新点「蓝牙 BLE」。',
                        style: TextStyle(
                          fontSize: 11,
                          height: 1.4,
                          color: Color(0xFF7A8290),
                        ),
                      ),
                    ),
                  if (_transport.tcpAddress != null)
                    _InfoRow(label: '远端', value: _transport.tcpAddress!),
                  const SizedBox(height: 8),
                  Row(
                    children: [
                      Expanded(
                        child: OutlinedButton(
                          onPressed: () => NativeBridge.instance
                              .invoke<void>('system.bluetooth')
                              .catchError((_) {}),
                          child: const Text('系统蓝牙'),
                        ),
                      ),
                      const SizedBox(width: 10),
                      Expanded(
                        child: OutlinedButton(
                          onPressed: () async {
                            // 注册 HID 属于蓝牙活动：先显式切到蓝牙模式再注册
                            if (!_transport.bluetoothMode) {
                              await _transport.select(Transport.ble);
                            }
                            await hid.register(silent: false);
                          },
                          child: const Text('注册 HID'),
                        ),
                      ),
                    ],
                  ),
                ],
              );
            },
          ),
        ),
        const _SectionTitle('局域网设备', icon: Icons.wifi_find_rounded),
        _Card(
          child: AnimatedBuilder(
            animation: Listenable.merge([_discovery, _transport]),
            builder: (context, _) {
              final hosts = _discovery.hosts;
              return Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  Row(
                    children: [
                      const Expanded(
                        child: Text(
                          '自动发现同一局域网内的电脑（参考 LocalSend）',
                          style: TextStyle(
                            fontSize: 12,
                            color: Color(0xFF7A8290),
                          ),
                        ),
                      ),
                      SizedBox(
                        height: 30,
                        child: OutlinedButton.icon(
                          onPressed: () => _discovery.rescan(),
                          icon: const Icon(Icons.refresh_rounded, size: 14),
                          label: const Text('扫描'),
                        ),
                      ),
                    ],
                  ),
                  if (hosts.isEmpty)
                    const Padding(
                      padding: EdgeInsets.only(top: 10),
                      child: Text(
                        '暂未发现电脑：请确认电脑端已启动并处于同一 Wi-Fi；也可使用扫码连接。',
                        style: TextStyle(
                          fontSize: 11,
                          color: Color(0xFF7A8290),
                          height: 1.4,
                        ),
                      ),
                    )
                  else ...[
                    const SizedBox(height: 8),
                    for (final host in hosts) ...[
                      _discoveredHostTile(host),
                      const SizedBox(height: 6),
                    ],
                  ],
                ],
              );
            },
          ),
        ),
        const _SectionTitle('连接方式', icon: Icons.wifi_rounded),
        _Card(
          child: AnimatedBuilder(
            animation: Listenable.merge([ble, hid, _transport]),
            builder: (context, _) {
              final tcpOn = _transport.tcpConnected;
              final usbLive = tcpOn && (_transport.tcpMode ?? '') == 'usb';
              final wifiLive = tcpOn && !usbLive;
              final btLive = ble.connected || hid.channel == 'bt';
              // 已连上时以真实链路为准，未连上时用用户最近点选的那个
              final pick = tcpOn ? (usbLive ? 'usb' : 'wifi') : _tcpPick;
              // 高亮优先级：真实连接 > 用户选择。否则会出现「明明连着 USB，
              // 却因为 transport 默认是 ble 而把蓝牙卡片点亮」的错位。
              final btActive = btLive || (!tcpOn && _transport.bluetoothMode);
              final usbActive =
                  usbLive ||
                  (!tcpOn &&
                      !btLive &&
                      _transport.transport == Transport.tcp &&
                      pick == 'usb');
              final wifiActive =
                  wifiLive ||
                  (!tcpOn &&
                      !btLive &&
                      _transport.transport == Transport.tcp &&
                      pick == 'wifi');
              return Column(
                children: [
                  Row(
                    children: [
                      Expanded(
                        child: _TransportCard(
                          active: btActive,
                          live: btLive,
                          icon: Icons.bluetooth,
                          title: '蓝牙 BLE',
                          subtitle: 'HID + GATT · 单次 60 秒',
                          accent: const Color(0xFF2D6BFF),
                          onTap: () async {
                            await _transport.select(Transport.ble);
                            setState(() {});
                          },
                        ),
                      ),
                      const SizedBox(width: 8),
                      Expanded(
                        child: _TransportCard(
                          active: usbActive || wifiActive,
                          live: tcpOn,
                          icon: Icons.link_rounded,
                          title: '网络 Net',
                          subtitle: 'Wi-Fi / USB / 公网',
                          accent: const Color(0xFF00B578),
                          onTap: () async {
                            await _transport.select(Transport.tcp);
                            await Future.delayed(
                              const Duration(milliseconds: 300),
                            );
                            if (mounted) setState(() {});
                          },
                        ),
                      ),
                    ],
                  ),
                  if (_transport.transport == Transport.tcp) _tcpPanel(),
                ],
              );
            },
          ),
        ),
      ],
    );
  }

  /// 局域网发现到的单台电脑：点击即连接/切换目标
  Widget _discoveredHostTile(DiscoveredHost host) {
    final active = _transport.tcpConnected &&
        (_transport.tcpAddress == host.address ||
            _transport.tcpAddress == host.host);
    final accent = active
        ? const Color(0xFF00B578)
        : const Color(0xFF2D6BFF);
    return InkWell(
      onTap: host.canConnect ? () => _connectHost(host) : null,
      borderRadius: BorderRadius.circular(8),
      child: Container(
        padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 8),
        decoration: BoxDecoration(
          color: const Color(0xFF0D0F13),
          borderRadius: BorderRadius.circular(8),
          border: Border.all(
            color: active ? accent : const Color(0xFF23272F),
          ),
        ),
        child: Row(
          children: [
            Icon(Icons.computer_rounded, size: 18, color: accent),
            const SizedBox(width: 10),
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(
                    host.name,
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                    style: const TextStyle(
                      fontSize: 13,
                      fontWeight: FontWeight.w600,
                      color: Color(0xFFD5DBE5),
                    ),
                  ),
                  const SizedBox(height: 2),
                  Text(
                    host.address,
                    style: const TextStyle(
                      fontSize: 11,
                      color: Color(0xFF7A8290),
                    ),
                  ),
                ],
              ),
            ),
            const SizedBox(width: 8),
            Text(
              active ? '已连接' : '连接',
              style: TextStyle(
                fontSize: 12,
                fontWeight: FontWeight.w600,
                color: accent,
              ),
            ),
          ],
        ),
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
                  style: const TextStyle(
                    fontSize: 13,
                    color: Color(0xFFD5DBE5),
                  ),
                  decoration: _inputDeco(hint: '5005'),
                  onSubmitted: (v) {
                    final p = int.tryParse(v);
                    if (p == null || p < 1024 || p > 65535) return;
                    _transport.setTcpPort(p);
                  },
                ),
              ),
              const Spacer(),
              SizedBox(
                height: 34,
                child: ElevatedButton(
                  style: ElevatedButton.styleFrom(
                    backgroundColor: const Color(0xFF00B578),
                    foregroundColor: Colors.white,
                    shape: RoundedRectangleBorder(
                      borderRadius: BorderRadius.circular(6),
                    ),
                    padding: const EdgeInsets.symmetric(horizontal: 12),
                    textStyle: const TextStyle(
                      fontSize: 12,
                      fontWeight: FontWeight.w600,
                    ),
                  ),
                  onPressed: () => _connectByCode(),
                  child: const Text('连接'),
                ),
              ),
            ],
          ),
          const SizedBox(height: 10),
          SizedBox(
            height: 34,
            child: TextField(
              controller: _codeController,
              style: const TextStyle(fontSize: 12, color: Color(0xFFD5DBE5)),
              decoration: _inputDeco(hint: 'szvoxtap://connect?host=...'),
            ),
          ),
        ],
      ),
    );
  }
}

/// 二级页：配置同步。
class SyncSettingsPage extends StatelessWidget {
  const SyncSettingsPage({super.key});

  @override
  Widget build(BuildContext context) {
    return _SubPage(
      title: '配置同步',
      children: [
        _Card(
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              const _InfoRow(label: '按键映射', value: '保存在电脑端'),
              const _InfoRow(label: '拉取', value: '连接后自动'),
              const _InfoRow(label: '最近的同步', value: '--'),
              const SizedBox(height: 11),
              Row(
                children: [
                  Expanded(
                    child: OutlinedButton(
                      onPressed: () => ScaffoldMessenger.of(context)
                          .showSnackBar(
                            const SnackBar(content: Text('配置会随连接自动从电脑端拉取')),
                          ),
                      child: const Text('从电脑端拉取'),
                    ),
                  ),
                  const SizedBox(width: 10),
                  Expanded(
                    child: OutlinedButton(
                      onPressed: () => ScaffoldMessenger.of(
                        context,
                      ).showSnackBar(const SnackBar(content: Text('当前没有配置冲突'))),
                      child: const Text('查看冲突'),
                    ),
                  ),
                ],
              ),
            ],
          ),
        ),
      ],
    );
  }
}

/// 二级页：语音输入模式。
class VoiceSettingsPage extends StatelessWidget {
  const VoiceSettingsPage({super.key});

  @override
  Widget build(BuildContext context) {
    final audio = AudioService.instance;
    final settings = AppSettings.instance;
    return _SubPage(
      title: '语音输入',
      children: [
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
              ],
            ),
          ),
        ),
        const SizedBox(height: 10),
        // 手机输入法出字：模式 1（手动发送）与模式 2（自动发送）为两个独立模式。
        AnimatedBuilder(
          animation: Listenable.merge([audio, settings]),
          builder: (context, _) {
            final auto = audio.mode == VoiceMode.imeAutoSend;
            return _Card(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  const _SubLabel('输入法出字'),
                  const Text(
                    '模式 1：转文字后停在输入框，手动点箭头发送。\n'
                    '模式 2：停顿时自动发到电脑，并清空输入框。',
                    style: TextStyle(
                      fontSize: 12,
                      height: 1.5,
                      color: Color(0xFF9AA3B2),
                    ),
                  ),
                  if (auto) ...[
                    const SizedBox(height: 8),
                    _SliderRow(
                      label: '判稳延迟',
                      value: settings.imeAutoSendDelay.toDouble(),
                      min: AppSettings.imeAutoSendDelayMinMs.toDouble(),
                      max: AppSettings.imeAutoSendDelayMaxMs.toDouble(),
                      display: '${settings.imeAutoSendDelay}ms',
                      onChanged: (v) => settings.setImeAutoSendDelay(v.round()),
                    ),
                    const Text(
                      '停止说话多久后发送，默认 700ms。',
                      style: TextStyle(fontSize: 11, color: Color(0xFF7A8290)),
                    ),
                  ],
                ],
              ),
            );
          },
        ),
      ],
    );
  }
}

/// 二级页：启动默认项（每次冷启动自动恢复 HID / 触控板 / 飞鼠）。
class BootDefaultsSettingsPage extends StatelessWidget {
  const BootDefaultsSettingsPage({super.key});

  @override
  Widget build(BuildContext context) {
    final settings = AppSettings.instance;
    return _SubPage(
      title: '启动默认项',
      children: [
        _Card(
          child: AnimatedBuilder(
            animation: settings,
            builder: (context, _) => Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                _SwitchRow(
                  label: 'HID',
                  value: settings.bootHidEnabled,
                  onChanged: settings.setBootHidEnabled,
                ),
                _SwitchRow(
                  label: '触控板',
                  value: settings.bootTouchpadEnabled,
                  onChanged: settings.setBootTouchpadEnabled,
                ),
                _SwitchRow(
                  label: '飞鼠',
                  value: settings.bootAirMouseEnabled,
                  onChanged: settings.setBootAirMouseEnabled,
                ),
              ],
            ),
          ),
        ),
        const SizedBox(height: 10),
        const _Card(
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              _SubLabel('生效方式'),
              Text(
                '每次冷启动 App 时自动恢复以上状态；在 App 内手动切换的开关只在本次运行有效，'
                '下次启动仍按这里的设置。',
                style: TextStyle(
                  fontSize: 12,
                  color: Color(0xFF8B94A3),
                  height: 1.5,
                ),
              ),
              _Divider(),
              _SubLabel('互斥关系'),
              Text(
                '飞鼠与触控板同一时刻只能开一个：飞鼠设为默认打开时优先进入飞鼠；'
                'MAC 全屏触控板模式下飞鼠不可用，会自动回落到触控板。'
                'HID 为独立总开关，关闭时只停指针链路，按键、语音、文字照常可用。',
                style: TextStyle(
                  fontSize: 12,
                  color: Color(0xFF8B94A3),
                  height: 1.5,
                ),
              ),
            ],
          ),
        ),
      ],
    );
  }
}

/// 二级页：手势与指针（速度、长按、系统模式、触控板手势与反馈）。
class GestureSettingsPage extends StatelessWidget {
  const GestureSettingsPage({super.key});

  @override
  Widget build(BuildContext context) {
    final hid = HidService.instance;
    final settings = AppSettings.instance;
    final transport = TransportService.instance;
    return _SubPage(
      title: '手势与指针',
      children: [
        _Card(
          child: AnimatedBuilder(
            animation: Listenable.merge([hid, settings]),
            builder: (context, _) => Column(
              children: [
                _SliderRow(
                  label: '触控板 WIN',
                  value: settings.touchpadDpiWin.toDouble(),
                  min: AppSettings.dpiMin.toDouble(),
                  max: AppSettings.dpiMax.toDouble(),
                  display: '${settings.touchpadDpiWin}',
                  onChanged: (v) => settings.setTouchpadDpiWin(
                    (v / AppSettings.dpiStep).round() * AppSettings.dpiStep,
                  ),
                ),
                _SliderRow(
                  label: '触控板 MAC',
                  value: settings.touchpadDpiMac.toDouble(),
                  min: AppSettings.dpiMin.toDouble(),
                  max: AppSettings.dpiMax.toDouble(),
                  display: '${settings.touchpadDpiMac}',
                  onChanged: (v) => settings.setTouchpadDpiMac(
                    (v / AppSettings.dpiStep).round() * AppSettings.dpiStep,
                  ),
                ),
                _SliderRow(
                  label: '长按时间',
                  value: settings.longPressMs.toDouble(),
                  min: AppSettings.longPressMinMs.toDouble(),
                  max: AppSettings.longPressMaxMs.toDouble(),
                  display: '${settings.longPressMs}ms',
                  // 每 100ms 一档，避免拖动时数值乱跳
                  onChanged: (v) => settings.setLongPressMs(
                    (v / AppSettings.longPressStepMs).round() *
                        AppSettings.longPressStepMs,
                  ),
                ),
                const Padding(
                  padding: EdgeInsets.only(bottom: 6),
                  child: Text(
                    '默认 1200ms（≥1 秒），把「静止按住」与「按住拖拽选中」在时间上分开；'
                    '右键主入口建议用双指轻点，对齐妙控板 / Windows 精确式触控板。',
                    style: TextStyle(
                      fontSize: 11,
                      color: Color(0xFF8B94A3),
                      height: 1.4,
                    ),
                  ),
                ),
                _ChoiceRow(
                  label: '长按动作',
                  value: settings.longPressAction,
                  options: const [
                    ('lookup', '查词'),
                    ('right', '右键'),
                    ('middle', '中键'),
                    ('off', '关闭'),
                  ],
                  onChanged: settings.setLongPressAction,
                ),
                _ChoiceRow(
                  label: '双指轻点',
                  value: settings.twoFingerClick,
                  options: const [
                    ('off', '关闭'),
                    ('middle', '中键'),
                    ('right', '右键'),
                  ],
                  onChanged: settings.setTwoFingerClick,
                ),
                _ChoiceRow(
                  label: '三指轻点',
                  value: settings.threeFingerClick,
                  options: const [
                    ('off', '关闭'),
                    ('middle', '中键'),
                    ('lookup', '查词'),
                  ],
                  onChanged: settings.setThreeFingerClick,
                ),
                _ChoiceRow(
                  label: '系统模式',
                  value: settings.platformMode,
                  options: const [('win', 'WIN（竖屏）'), ('mac', 'MAC（全屏横屏）')],
                  onChanged: (v) {
                    settings.setPlatformMode(v);
                    transport.syncPlatformMode();
                  },
                ),
                _SliderRow(
                  label: '滚动速度',
                  value: settings.scrollSpeed,
                  min: 0.4,
                  max: 2.5,
                  display: '${settings.scrollSpeed.toStringAsFixed(1)}x',
                  onChanged: (v) =>
                      settings.setScrollSpeed((v * 10).round() / 10),
                ),
                _SwitchRow(
                  label: '多指手势',
                  value: settings.multiFingerGestures,
                  onChanged: settings.setMultiFingerGestures,
                ),
                _SwitchRow(
                  label: '三指拖移',
                  value: settings.threeFingerDrag,
                  onChanged: settings.setThreeFingerDrag,
                ),
                _SwitchRow(
                  label: '捏合缩放',
                  value: settings.pinchZoom,
                  onChanged: settings.setPinchZoom,
                ),
                _SwitchRow(
                  label: '双指旋转',
                  value: settings.rotateEnabled,
                  onChanged: settings.setRotateEnabled,
                ),
                _SwitchRow(
                  label: '触感反馈',
                  value: settings.hapticEnabled,
                  onChanged: settings.setHapticEnabled,
                ),
                _ChoiceRow(
                  label: '反馈强度',
                  value: settings.hapticLevel,
                  options: const [
                    ('system', '系统默认'),
                    ('light', '轻'),
                    ('medium', '中'),
                    ('strong', '强'),
                  ],
                  onChanged: (v) {
                    unawaited(settings.setHapticLevel(v));
                    unawaited(HapticService.instance.feedback());
                  },
                ),
                _ChoiceRow(
                  label: '震动节奏',
                  value: settings.hapticRhythm,
                  options: const [
                    ('system', '系统默认'),
                    ('short', '短促'),
                    ('standard', '标准'),
                    ('double', '双击'),
                    ('long', '长震'),
                  ],
                  onChanged: (v) {
                    unawaited(settings.setHapticRhythm(v));
                    unawaited(HapticService.instance.feedback());
                  },
                ),
                _SwitchRow(
                  label: '手掌过滤',
                  value: settings.palmRejection,
                  onChanged: settings.setPalmRejection,
                ),
                _SwitchRow(
                  label: '边缘防误触',
                  value: settings.edgeFilter,
                  onChanged: settings.setEdgeFilter,
                ),
                _SwitchRow(
                  label: '压感重按',
                  value: settings.pressureClick,
                  onChanged: settings.setPressureClick,
                ),
                _SwitchRow(
                  label: '显示轨迹',
                  value: settings.showTrail,
                  onChanged: settings.setShowTrail,
                ),
                const TrailSettingsTiles(),
              ],
            ),
          ),
        ),
      ],
    );
  }
}

/// 二级页：多指手势自定义（四指 / 五指动作映射）。
class MultiGestureSettingsPage extends StatelessWidget {
  const MultiGestureSettingsPage({super.key});

  @override
  Widget build(BuildContext context) {
    final settings = AppSettings.instance;
    return _SubPage(
      title: '多指手势',
      children: [
        _Card(
          child: AnimatedBuilder(
            animation: settings,
            builder: (context, _) => Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                _DropdownRow(
                  label: '四指左滑',
                  value: settings.fourLeftAction,
                  options: AppSettings.gestureActionOptions,
                  onChanged: (v) => settings.setFourAction('left', v),
                ),
                _DropdownRow(
                  label: '四指右滑',
                  value: settings.fourRightAction,
                  options: AppSettings.gestureActionOptions,
                  onChanged: (v) => settings.setFourAction('right', v),
                ),
                _DropdownRow(
                  label: '四指上滑',
                  value: settings.fourUpAction,
                  options: AppSettings.gestureActionOptions,
                  onChanged: (v) => settings.setFourAction('up', v),
                ),
                _DropdownRow(
                  label: '四指下滑',
                  value: settings.fourDownAction,
                  options: AppSettings.gestureActionOptions,
                  onChanged: (v) => settings.setFourAction('down', v),
                ),
                const _Divider(),
                _DropdownRow(
                  label: '五指轻点',
                  value: settings.fiveTapAction,
                  options: AppSettings.gestureActionOptions,
                  onChanged: (v) => settings.setFiveAction('tap', v),
                ),
                _DropdownRow(
                  label: '五指双击',
                  value: settings.fiveDoubleTapAction,
                  options: AppSettings.gestureActionOptions,
                  onChanged: (v) => settings.setFiveAction('double', v),
                ),
                _DropdownRow(
                  label: '五指捏合',
                  value: settings.fivePinchAction,
                  options: AppSettings.gestureActionOptions,
                  onChanged: (v) => settings.setFiveAction('pinch', v),
                ),
                _DropdownRow(
                  label: '五指张开',
                  value: settings.fiveSpreadAction,
                  options: AppSettings.gestureActionOptions,
                  onChanged: (v) => settings.setFiveAction('spread', v),
                ),
              ],
            ),
          ),
        ),
      ],
    );
  }
}

/// 二级页：MAC 全屏触控板（胶囊与侧键）。
class MacPadSettingsPage extends StatelessWidget {
  const MacPadSettingsPage({super.key});

  @override
  Widget build(BuildContext context) {
    final settings = AppSettings.instance;
    return _SubPage(
      title: 'MAC 全屏触控板',
      children: [
        _Card(
          child: AnimatedBuilder(
            animation: settings,
            builder: (context, _) => Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                _SwitchRow(
                  label: '显示胶囊',
                  value: settings.macCapsuleVisible,
                  onChanged: settings.setMacCapsuleVisible,
                ),
                _SliderRow(
                  label: '胶囊透明度',
                  value: settings.macCapsuleOpacity,
                  min: 0.15,
                  max: 1.0,
                  display: '${(settings.macCapsuleOpacity * 100).round()}%',
                  onChanged: (v) =>
                      settings.setMacCapsuleOpacity((v * 100).round() / 100),
                ),
                const _Divider(),
                const _SubLabel('固定按键布局'),
                const Text(
                  '左列：主页（打开资源管理器）/ 桌面（显示桌面）/ Fn / 空格\n'
                  '右列：Esc / Backspace / 多功能键（方向 + OK）\n'
                  'Fn：弹出 Fn 自定义键选择框，同时弹出右侧多功能键 Fn 层（音量 ± / 上一首 / 下一首）。',
                  style: TextStyle(
                    fontSize: 12,
                    height: 1.6,
                    color: Color(0xFF9AA3B2),
                  ),
                ),
                const _Divider(),
                const _SubLabel('Fn 弹出面板 · 自定义按键（可多选，最多 8 个）'),
                const Text(
                  '勾选的按键会出现在 Fn 弹出面板里，点按即向电脑发送对应按键；'
                  '「自定义键 1/2/3」的最终键值可在电脑端「按键映射」里修改（如自定义键 1 默认 F4）。',
                  style: TextStyle(
                    fontSize: 11,
                    height: 1.5,
                    color: Color(0xFF7A8290),
                  ),
                ),
                const SizedBox(height: 8),
                Wrap(
                  spacing: 8,
                  runSpacing: 8,
                  children: [
                    for (final (id, _) in AppSettings.macFnKeyCatalog)
                      _FnKeyChip(
                        id: id,
                        label: AppSettings.macFnKeyLabel(
                          id,
                          settings.keyLabels,
                        ),
                        selected: settings.macFnKeys.contains(id),
                        onTap: () => settings.toggleMacFnKey(id),
                      ),
                  ],
                ),
              ],
            ),
          ),
        ),
      ],
    );
  }
}

/// MAC 设置页：Fn 面板自定义按键多选 chip
class _FnKeyChip extends StatelessWidget {
  const _FnKeyChip({
    required this.id,
    required this.label,
    required this.selected,
    required this.onTap,
  });

  final String id;
  final String label;
  final bool selected;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    return InkWell(
      onTap: onTap,
      borderRadius: BorderRadius.circular(9),
      child: Container(
        padding: const EdgeInsets.symmetric(horizontal: 11, vertical: 7),
        decoration: BoxDecoration(
          color: selected
              ? const Color(0xFF2D6BFF).withValues(alpha: 0.22)
              : const Color(0xFF1A1F27),
          borderRadius: BorderRadius.circular(9),
          border: Border.all(
            color: selected ? const Color(0xFF2D6BFF) : const Color(0xFF2A2F3A),
          ),
        ),
        child: Text(
          label,
          style: TextStyle(
            fontSize: 12,
            fontWeight: selected ? FontWeight.w700 : FontWeight.w500,
            color: selected ? const Color(0xFFBFD3FF) : const Color(0xFF9AA3B2),
          ),
        ),
      ),
    );
  }
}

/// 二级页：飞鼠（体感指针）。
class AirMouseSettingsPage extends StatelessWidget {
  const AirMouseSettingsPage({super.key});

  @override
  Widget build(BuildContext context) {
    final settings = AppSettings.instance;
    final air = AirMouse.instance;
    final link = CursorLink.instance;
    final transport = TransportService.instance;
    return _SubPage(
      title: '飞鼠',
      children: [
        _Card(
          child: AnimatedBuilder(
            animation: Listenable.merge([
              settings,
              air,
              link,
              transport,
              InputModeController.instance,
            ]),
            builder: (context, _) {
              final tcp = transport.tcpConnected;
              final linkText = link.live
                  ? '${link.px}, ${link.py} · ${link.screenW}×${link.screenH}'
                  : (tcp ? '已连接，等待电脑回传…' : '不可用（需 USB / Wi-Fi 连接）');
              return Column(
                children: [
                  _InfoRow(label: '状态', value: air.statusText),
                  _InfoRow(label: '光标', value: linkText),
                  if (InputModeController.airMouseAllowed)
                    _SwitchRow(
                      label: '开启飞鼠',
                      value:
                          InputModeController.instance.mode ==
                          InputMode.airmouse,
                      onChanged: (v) => InputModeController.instance.select(
                        v ? InputMode.airmouse : InputMode.touchpad,
                      ),
                    )
                  else
                    _InfoRow(label: '飞鼠', value: 'MAC 模式已禁用'),
                  _SliderRow(
                    label: '飞鼠 WIN',
                    value: settings.airDpiWin.toDouble(),
                    min: AppSettings.dpiMin.toDouble(),
                    max: AppSettings.dpiMax.toDouble(),
                    display: '${settings.airDpiWin}',
                    onChanged: (v) => settings.setAirDpiWin(
                      (v / AppSettings.dpiStep).round() * AppSettings.dpiStep,
                    ),
                  ),
                  _SliderRow(
                    label: '飞鼠 MAC',
                    value: settings.airDpiMac.toDouble(),
                    min: AppSettings.dpiMin.toDouble(),
                    max: AppSettings.dpiMax.toDouble(),
                    display: '${settings.airDpiMac}',
                    onChanged: (v) => settings.setAirDpiMac(
                      (v / AppSettings.dpiStep).round() * AppSettings.dpiStep,
                    ),
                  ),
                  _SliderRow(
                    label: '平滑',
                    value: settings.airSmoothing,
                    min: 0.0,
                    max: 0.8,
                    display: settings.airSmoothing.toStringAsFixed(2),
                    onChanged: settings.setAirSmoothing,
                  ),
                  _SliderRow(
                    label: '箭头大小',
                    value: settings.airArrowSize,
                    min: 12,
                    max: 56,
                    display: settings.airArrowSize.toStringAsFixed(0),
                    onChanged: (v) =>
                        settings.setAirArrow(settings.airArrowColor, v),
                  ),
                  _SwitchRow(
                    label: '上下反向',
                    value: settings.airInvertY,
                    onChanged: settings.setAirInvertY,
                  ),
                  _ColorRow(
                    label: '箭头颜色',
                    color: Color(settings.airArrowColor),
                    onPick: (c) => settings.setAirArrow(
                      c.toARGB32(),
                      settings.airArrowSize,
                    ),
                  ),
                  // 找回光标：两个动作分工不同，别合并
                  //   重定位 = 把「手机当前姿态」设为零点（不需要读坐标，蓝牙也能用）
                  //   一键回中 = 让电脑把光标拉回屏幕中心（需要 USB / Wi-Fi 回传）
                  Padding(
                    padding: const EdgeInsets.only(top: 8),
                    child: Row(
                      children: [
                        Expanded(
                          child: _MiniButton(
                            icon: Icons.my_location_rounded,
                            label: '重定位',
                            onTap: () {
                              air.reanchor();
                              link.requestOnce();
                            },
                          ),
                        ),
                        const SizedBox(width: 8),
                        Expanded(
                          child: _MiniButton(
                            icon: Icons.center_focus_strong_rounded,
                            label: '一键回中',
                            onTap: () => link.recenter(),
                          ),
                        ),
                      ],
                    ),
                  ),
                ],
              );
            },
          ),
        ),
      ],
    );
  }
}

/// 二级页：调试模式与调试日志。
class DebugSettingsPage extends StatelessWidget {
  const DebugSettingsPage({super.key});

  Future<void> _copyDebugLog(BuildContext context) async {
    await DebugLog.instance.copyToClipboard();
    if (!context.mounted) return;
    ScaffoldMessenger.of(context)
        .showSnackBar(const SnackBar(content: Text('调试日志已复制到剪贴板')));
  }

  void _showDebugLog(BuildContext context) {
    showDialog<void>(
      context: context,
      builder: (dialogContext) {
        return AlertDialog(
          backgroundColor: const Color(0xFF15171C),
          title: const Text('调试日志', style: TextStyle(fontSize: 16)),
          content: SizedBox(
            width: double.maxFinite,
            height: 420,
            child: AnimatedBuilder(
              animation: DebugLog.instance,
              builder: (context, _) {
                final lines = DebugLog.instance.lines;
                if (lines.isEmpty) {
                  return const Text(
                    '暂无调试日志',
                    style: TextStyle(fontSize: 12, color: Color(0xFF6E7686)),
                  );
                }
                return SingleChildScrollView(
                  reverse: true,
                  child: SelectableText(
                    lines.join('\n'),
                    style: const TextStyle(
                      fontSize: 10.5,
                      height: 1.45,
                      fontFamily: 'monospace',
                      color: Color(0xFFB9C1CE),
                    ),
                  ),
                );
              },
            ),
          ),
          actions: [
            TextButton(
              onPressed: () {
                DebugLog.instance.clear();
              },
              child: const Text('清空'),
            ),
            TextButton(
              onPressed: () async {
                await DebugLog.instance.copyToClipboard();
              },
              child: const Text('复制'),
            ),
            TextButton(
              onPressed: () => Navigator.of(dialogContext).pop(),
              child: const Text('关闭'),
            ),
          ],
        );
      },
    );
  }

  @override
  Widget build(BuildContext context) {
    final settings = AppSettings.instance;
    return _SubPage(
      title: '调试',
      children: [
        _Card(
          child: AnimatedBuilder(
            animation: settings,
            builder: (context, _) => Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                _SwitchRow(
                  label: '调试模式',
                  value: settings.debugMode,
                  onChanged: settings.setDebugMode,
                ),
                const Divider(height: 1, color: Color(0xFF232833)),
                _SwitchRow(
                  label: '转发调试日志到电脑',
                  value: settings.debugForward,
                  onChanged: settings.setDebugForward,
                ),
                const Divider(height: 1, color: Color(0xFF232833)),
                Row(
                  children: [
                    Expanded(
                      child: OutlinedButton(
                        onPressed: () => _showDebugLog(context),
                        child: const Text('查看日志'),
                      ),
                    ),
                    const SizedBox(width: 10),
                    Expanded(
                      child: OutlinedButton(
                        onPressed: () => _copyDebugLog(context),
                        child: const Text('复制日志'),
                      ),
                    ),
                  ],
                ),
              ],
            ),
          ),
        ),
      ],
    );
  }
}

/// 二级页：关于 + 检查更新 / 下载安装更新。
class AboutSettingsPage extends StatefulWidget {
  const AboutSettingsPage({super.key});

  @override
  State<AboutSettingsPage> createState() => _AboutSettingsPageState();
}

class _AboutSettingsPageState extends State<AboutSettingsPage> {
  bool _checking = false;
  bool _downloading = false;
  double _progress = 0;
  bool _statusIsError = false;
  String? _status;
  AppRelease? _release;
  AppAsset? _asset;
  bool _hasUpdate = false;
  String? _downloadedPath;

  Future<void> _openUrl(BuildContext context, String url) async {
    var ok = false;
    try {
      ok = await NativeBridge.instance.openUrl(url);
    } catch (_) {
      ok = false;
    }
    if (!context.mounted || ok) return;
    ScaffoldMessenger.of(context).showSnackBar(
      SnackBar(
        content: Text('无法打开浏览器，请手动访问 $url'),
        backgroundColor: const Color(0xFFE85D5D),
      ),
    );
  }

  Future<void> _checkUpdate() async {
    if (_checking || _downloading) return;
    setState(() {
      _checking = true;
      _statusIsError = false;
      _status = '正在检查更新…';
    });
    try {
      final result = await UpdateService.instance.check(appVersionName);
      if (!mounted) return;
      setState(() {
        _checking = false;
        _release = result.release;
        _hasUpdate = result.hasUpdate;
        _asset = result.asset;
        _downloadedPath = null;
        _status = result.hasUpdate
            ? '发现新版本 ${result.release.tagName}'
            : '已是最新版本 v$appVersionName';
      });
    } on UpdateException catch (e) {
      if (!mounted) return;
      setState(() {
        _checking = false;
        _statusIsError = true;
        _status = '检查更新失败：${e.message}';
      });
    } catch (e) {
      if (!mounted) return;
      setState(() {
        _checking = false;
        _statusIsError = true;
        _status = '检查更新失败：$e';
      });
    }
  }

  Future<void> _downloadAndInstall() async {
    final release = _release;
    final asset = _asset;
    if (release == null || asset == null || _downloading) return;
    final existing = _downloadedPath;
    if (existing != null) {
      await _installApk(existing);
      return;
    }
    setState(() {
      _downloading = true;
      _progress = 0;
      _statusIsError = false;
      _status = '正在下载更新… 0%';
    });
    try {
      final path = await UpdateService.instance.downloadApk(
        release,
        asset,
        onProgress: (got, total) {
          if (!mounted || total <= 0) return;
          final pct = (got * 100 / total).clamp(0, 100).toDouble();
          setState(() {
            _progress = pct;
            _status =
                '正在下载更新… ${pct.round()}%'
                '（${(got / 1048576).toStringAsFixed(1)} / '
                '${(total / 1048576).toStringAsFixed(1)} MB）';
          });
        },
      );
      if (!mounted) return;
      setState(() {
        _downloading = false;
        _downloadedPath = path;
        _status = '下载完成，正在拉起安装器…';
      });
      await _installApk(path);
    } on UpdateException catch (e) {
      if (!mounted) return;
      setState(() {
        _downloading = false;
        _statusIsError = true;
        _status = '下载失败：${e.message}';
      });
    } catch (e) {
      if (!mounted) return;
      setState(() {
        _downloading = false;
        _statusIsError = true;
        _status = '下载失败：$e';
      });
    }
  }

  Future<void> _installApk(String path) async {
    try {
      final state = await NativeBridge.instance.installApk(path);
      if (!mounted) return;
      setState(() {
        _statusIsError = installStateIsError(state);
        _status = installStateMessage(state);
      });
    } catch (e) {
      if (!mounted) return;
      setState(() {
        _statusIsError = true;
        _status = '无法启动安装器：$e';
      });
    }
  }

  @override
  Widget build(BuildContext context) {
    final release = _release;
    final asset = _asset;
    final notes = (release?.notes ?? '').trim();
    return _SubPage(
      title: '关于',
      children: [
        _Card(
          child: Column(
            children: [
              _InfoRow(label: '产品', value: 'szVoxTap'),
              _InfoRow(label: '版本', value: appVersion),
              _InfoRow(label: '协议', value: 'VX v1'),
              _InfoRow(label: '电脑端', value: 'voxtap-win'),
              _LinkRow(
                label: 'GitHub',
                value: kGithubRepoUrl,
                onTap: () => _openUrl(context, kGithubRepoUrl),
              ),
            ],
          ),
        ),
        const SizedBox(height: 12),
        _Card(
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              Row(
                children: [
                  const Text(
                    '当前版本',
                    style: TextStyle(fontSize: 12, color: Color(0xFF7A8290)),
                  ),
                  const Spacer(),
                  Text(
                    'v$appVersionName',
                    style: const TextStyle(
                      fontSize: 12,
                      color: Color(0xFFD5DBE5),
                    ),
                  ),
                ],
              ),
              if (release != null)
                Padding(
                  padding: const EdgeInsets.only(top: 4),
                  child: Row(
                    children: [
                      const Text(
                        '最新版本',
                        style: TextStyle(
                          fontSize: 12,
                          color: Color(0xFF7A8290),
                        ),
                      ),
                      const Spacer(),
                      Text(
                        release.tagName,
                        style: TextStyle(
                          fontSize: 12,
                          color: _hasUpdate
                              ? const Color(0xFF00B578)
                              : const Color(0xFFD5DBE5),
                        ),
                      ),
                    ],
                  ),
                ),
              const SizedBox(height: 10),
              SizedBox(
                width: double.infinity,
                height: 38,
                child: ElevatedButton.icon(
                  onPressed: _checking || _downloading ? null : _checkUpdate,
                  icon: Icon(
                    _checking
                        ? Icons.hourglass_top_rounded
                        : Icons.system_update_alt_rounded,
                    size: 17,
                  ),
                  label: Text(
                    _checking ? '正在检查更新…' : (_downloading ? '下载中…' : '检查更新'),
                    style: const TextStyle(
                      fontSize: 13,
                      fontWeight: FontWeight.w600,
                    ),
                  ),
                  style: ElevatedButton.styleFrom(
                    backgroundColor: const Color(0x1A00B578),
                    foregroundColor: const Color(0xFF00B578),
                    disabledBackgroundColor: const Color(0x0D00B578),
                    disabledForegroundColor: const Color(0x6600B578),
                    shape: RoundedRectangleBorder(
                      borderRadius: BorderRadius.circular(8),
                    ),
                    elevation: 0,
                  ),
                ),
              ),
              if (_status != null)
                Padding(
                  padding: const EdgeInsets.only(top: 2, bottom: 2),
                  child: Text(
                    _status!,
                    style: TextStyle(
                      fontSize: 12,
                      color: _statusIsError
                          ? const Color(0xFFE85D5D)
                          : const Color(0xFFB9C1CE),
                    ),
                  ),
                ),
              if (_downloading) ...[
                const SizedBox(height: 6),
                LinearProgressIndicator(
                  value: _progress > 0 ? _progress / 100 : null,
                  backgroundColor: const Color(0xFF23272F),
                  color: const Color(0xFF00B578),
                ),
              ],
              if (_hasUpdate && release != null) ...[
                const _Divider(),
                if (asset != null)
                  _InfoRow(
                    label: '安装包',
                    value:
                        '${asset.name} · ${(asset.size / 1048576).toStringAsFixed(0)} MB',
                  ),
                if (asset != null && asset.name.toLowerCase().contains('debug'))
                  const Padding(
                    padding: EdgeInsets.only(top: 4, bottom: 4),
                    child: Text(
                      '发布页目前只有 debug 签名包；若当前是正式版，覆盖安装会被系统拒绝，需先卸载或手动下载。',
                      style: TextStyle(
                        fontSize: 11,
                        height: 1.4,
                        color: Color(0xFFE0A44D),
                      ),
                    ),
                  ),
                if (notes.isNotEmpty)
                  Padding(
                    padding: const EdgeInsets.only(bottom: 6),
                    child: Text(
                      notes.length > 300
                          ? '${notes.substring(0, 300)}…'
                          : notes,
                      style: const TextStyle(
                        fontSize: 11,
                        color: Color(0xFF7A8290),
                      ),
                    ),
                  ),
                if (asset == null)
                  const Padding(
                    padding: EdgeInsets.only(bottom: 6),
                    child: Text(
                      '该版本未附带 Android 安装包，请打开发布页手动下载',
                      style: TextStyle(fontSize: 11, color: Color(0xFFE85D5D)),
                    ),
                  ),
                Row(
                  children: [
                    if (asset != null)
                      Expanded(
                        child: SizedBox(
                          height: 34,
                          child: ElevatedButton(
                            style: ElevatedButton.styleFrom(
                              backgroundColor: const Color(0xFF00B578),
                              foregroundColor: Colors.white,
                              shape: RoundedRectangleBorder(
                                borderRadius: BorderRadius.circular(6),
                              ),
                              padding: const EdgeInsets.symmetric(
                                horizontal: 12,
                              ),
                              textStyle: const TextStyle(
                                fontSize: 12,
                                fontWeight: FontWeight.w600,
                              ),
                            ),
                            onPressed: _downloading
                                ? null
                                : _downloadAndInstall,
                            child: Text(
                              _downloading
                                  ? '下载中…'
                                  : (_downloadedPath != null
                                        ? '安装更新'
                                        : '下载并更新'),
                            ),
                          ),
                        ),
                      ),
                    if (asset != null) const SizedBox(width: 8),
                    SizedBox(
                      height: 34,
                      child: OutlinedButton(
                        onPressed: () => _openUrl(
                          context,
                          release.htmlUrl.isEmpty
                              ? kReleasesPageUrl
                              : release.htmlUrl,
                        ),
                        style: OutlinedButton.styleFrom(
                          padding: const EdgeInsets.symmetric(horizontal: 12),
                          textStyle: const TextStyle(
                            fontSize: 12,
                            fontWeight: FontWeight.w600,
                          ),
                        ),
                        child: const Text('打开发布页'),
                      ),
                    ),
                  ],
                ),
              ],
            ],
          ),
        ),
      ],
    );
  }
}

/// 二级设置页统一骨架：深色背景 + 标题栏 + 可滚动内容。
class _SubPage extends StatelessWidget {
  const _SubPage({required this.title, required this.children, this.actions});

  final String title;
  final List<Widget> children;
  final List<Widget>? actions;

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      backgroundColor: const Color(0xFF0D0F13),
      appBar: AppBar(
        backgroundColor: const Color(0xFF0D0F13),
        elevation: 0,
        title: Text(title, style: const TextStyle(fontSize: 17)),
        actions: actions,
      ),
      body: ListView(
        padding: const EdgeInsets.fromLTRB(16, 8, 16, 28),
        children: children,
      ),
    );
  }
}

/// 设置主页的连接概览卡片：状态实时刷新，可快速断开。
class _ConnectionOverviewCard extends StatelessWidget {
  const _ConnectionOverviewCard({
    required this.transport,
    required this.hid,
    required this.ble,
    required this.onDisconnect,
  });

  final TransportService transport;
  final HidService hid;
  final BleService ble;
  final VoidCallback onDisconnect;

  @override
  Widget build(BuildContext context) {
    return AnimatedBuilder(
      animation: Listenable.merge([transport, hid, ble]),
      builder: (context, _) {
        final tcpOn = transport.tcpConnected;
        final usb = tcpOn && (transport.tcpMode ?? '') == 'usb';
        final btOn =
            hid.channel == 'bt' || hid.channel == 'ble' || ble.connected;
        final connected = tcpOn || btOn;
        final error = transport.tcpError;
        final color = error != null
            ? const Color(0xFFE85D5D)
            : (connected ? const Color(0xFF00B578) : const Color(0xFF6E7686));
        final title =
            error ??
            (!connected
                ? '当前未连接电脑'
                : usb
                ? 'USB 直连 · ${transport.tcpAddress ?? ''}'
                : tcpOn
                ? 'Wi-Fi 直连 · ${transport.tcpAddress ?? ''}'
                : hid.channel == 'bt'
                ? '蓝牙 HID 已连接'
                : hid.channel == 'ble'
                ? '蓝牙 BLE 已连接'
                : '蓝牙 BLE 已连接');
        final channelText = usb
            ? 'USB（adb reverse / USB 网络）'
            : tcpOn
            ? 'Wi-Fi（同一局域网）'
            : hid.channel == 'bt'
            ? '蓝牙 HID'
            : hid.channel == 'ble'
            ? '蓝牙 BLE GATT'
            : btOn
            ? '蓝牙 BLE'
            : '无';
        final subtitle = connected
            ? '$channelText · ${hid.statusText}'
            : '选择「连接与网络」配置蓝牙或 Wi-Fi/USB 直连';
        return _Card(
          child: Row(
            children: [
              Container(
                width: 10,
                height: 10,
                decoration: BoxDecoration(
                  color: color,
                  shape: BoxShape.circle,
                  boxShadow: [
                    BoxShadow(
                      color: color.withValues(alpha: 0.45),
                      blurRadius: 10,
                    ),
                  ],
                ),
              ),
              const SizedBox(width: 10),
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      title,
                      style: TextStyle(
                        fontSize: 13,
                        fontWeight: FontWeight.w600,
                        color: color,
                      ),
                    ),
                    const SizedBox(height: 3),
                    Text(
                      subtitle,
                      style: const TextStyle(
                        fontSize: 11,
                        color: Color(0xFF6E7686),
                      ),
                    ),
                  ],
                ),
              ),
              if (connected) ...[
                const SizedBox(width: 8),
                SizedBox(
                  height: 30,
                  child: OutlinedButton(
                    onPressed: onDisconnect,
                    style: OutlinedButton.styleFrom(
                      padding: const EdgeInsets.symmetric(horizontal: 12),
                      textStyle: const TextStyle(
                        fontSize: 11,
                        fontWeight: FontWeight.w600,
                      ),
                    ),
                    child: const Text('断开'),
                  ),
                ),
              ],
            ],
          ),
        );
      },
    );
  }
}

/// 设置主页的分类入口行：图标 + 标题 + 当前状态摘要 + 箭头。
class _NavRow extends StatelessWidget {
  const _NavRow({
    required this.icon,
    required this.title,
    this.subtitle,
    required this.onTap,
  });

  static const _accent = Color(0xFF2D6BFF);

  final IconData icon;
  final String title;
  final String? subtitle;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    return InkWell(
      onTap: onTap,
      borderRadius: BorderRadius.circular(8),
      child: Padding(
        padding: const EdgeInsets.symmetric(vertical: 10, horizontal: 2),
        child: Row(
          children: [
            Container(
              width: 32,
              height: 32,
              decoration: BoxDecoration(
                color: _accent.withValues(alpha: 0.14),
                borderRadius: BorderRadius.circular(9),
              ),
              child: Icon(icon, size: 17, color: _accent),
            ),
            const SizedBox(width: 12),
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(
                    title,
                    style: const TextStyle(
                      fontSize: 13.5,
                      fontWeight: FontWeight.w600,
                      color: Color(0xFFD5DBE5),
                    ),
                  ),
                  if (subtitle != null) ...[
                    const SizedBox(height: 2),
                    Text(
                      subtitle!,
                      maxLines: 2,
                      overflow: TextOverflow.ellipsis,
                      style: const TextStyle(
                        fontSize: 11,
                        height: 1.3,
                        color: Color(0xFF7A8290),
                      ),
                    ),
                  ],
                ],
              ),
            ),
            const SizedBox(width: 8),
            const Icon(
              Icons.chevron_right_rounded,
              size: 20,
              color: Color(0xFF4A515E),
            ),
          ],
        ),
      ),
    );
  }
}

class _NavDivider extends StatelessWidget {
  const _NavDivider();

  @override
  Widget build(BuildContext context) {
    return const Padding(
      padding: EdgeInsets.symmetric(vertical: 2),
      child: Divider(height: 1, thickness: 1, color: Color(0xFF1E232C)),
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

class _FieldLabel extends StatelessWidget {
  const _FieldLabel(this.text);

  final String text;

  @override
  Widget build(BuildContext context) {
    return Text(
      text,
      style: const TextStyle(fontSize: 12, color: Color(0xFF7A8290)),
    );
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
      child: Text(
        text,
        style: const TextStyle(fontSize: 10, color: Color(0xFF00B578)),
      ),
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
            width: 64,
            child: Text(
              label,
              style: const TextStyle(fontSize: 12, color: Color(0xFF7A8290)),
            ),
          ),
          Expanded(
            child: Text(
              value,
              style: const TextStyle(fontSize: 12, color: Color(0xFFB9C1CE)),
            ),
          ),
        ],
      ),
    );
  }
}

class _LinkRow extends StatelessWidget {
  const _LinkRow({
    required this.label,
    required this.value,
    required this.onTap,
  });

  final String label;
  final String value;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    return InkWell(
      onTap: onTap,
      borderRadius: BorderRadius.circular(6),
      child: Padding(
        padding: const EdgeInsets.symmetric(vertical: 6),
        child: Row(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            SizedBox(
              width: 64,
              child: Text(
                label,
                style: const TextStyle(fontSize: 12, color: Color(0xFF7A8290)),
              ),
            ),
            Expanded(
              child: Text(
                value,
                style: const TextStyle(
                  fontSize: 12,
                  color: Color(0xFF00B578),
                  decoration: TextDecoration.underline,
                ),
              ),
            ),
          ],
        ),
      ),
    );
  }
}

class _Divider extends StatelessWidget {
  const _Divider();

  @override
  Widget build(BuildContext context) {
    return const Padding(
      padding: EdgeInsets.symmetric(vertical: 8),
      child: Divider(height: 1, thickness: 1, color: Color(0xFF1E232C)),
    );
  }
}

class _SubLabel extends StatelessWidget {
  const _SubLabel(this.text);

  final String text;

  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: const EdgeInsets.only(top: 4, bottom: 4),
      child: Text(
        text,
        style: const TextStyle(
          fontSize: 11.5,
          fontWeight: FontWeight.w700,
          color: Color(0xFF8B94A3),
        ),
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
          width: _rowLabelWidth,
          child: Text(
            label,
            style: const TextStyle(fontSize: 12, color: Color(0xFFB9C1CE)),
          ),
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
          child: Text(
            display,
            textAlign: TextAlign.right,
            style: const TextStyle(fontSize: 11, color: Color(0xFF7A8290)),
          ),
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
            width: _rowLabelWidth,
            child: Text(
              label,
              style: const TextStyle(fontSize: 12, color: Color(0xFFB9C1CE)),
            ),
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
                        horizontal: 12,
                        vertical: 5,
                      ),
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

/// 一行「标签 + 下拉选择」（动作较多时使用，避免大量选项胶囊换行）
class _DropdownRow extends StatelessWidget {
  const _DropdownRow({
    required this.label,
    required this.value,
    required this.options,
    required this.onChanged,
  });

  final String label;
  final String value;
  final List<(String, String)> options;
  final ValueChanged<String> onChanged;

  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 4),
      child: Row(
        children: [
          SizedBox(
            width: _rowLabelWidth,
            child: Text(
              label,
              style: const TextStyle(fontSize: 12, color: Color(0xFFB9C1CE)),
            ),
          ),
          Expanded(
            child: _DropdownBox(
              value: value,
              options: options,
              onChanged: onChanged,
            ),
          ),
        ],
      ),
    );
  }
}

class _DropdownBox extends StatelessWidget {
  const _DropdownBox({
    required this.value,
    required this.options,
    required this.onChanged,
  });

  final String value;
  final List<(String, String)> options;
  final ValueChanged<String> onChanged;

  @override
  Widget build(BuildContext context) {
    final safe = options.any((e) => e.$1 == value) ? value : options.first.$1;
    return Container(
      height: 34,
      padding: const EdgeInsets.symmetric(horizontal: 9),
      decoration: BoxDecoration(
        color: const Color(0xFF0D0F13),
        borderRadius: BorderRadius.circular(9),
        border: Border.all(color: const Color(0xFF2A2F3A)),
      ),
      child: DropdownButtonHideUnderline(
        child: DropdownButton<String>(
          value: safe,
          isExpanded: true,
          isDense: true,
          dropdownColor: const Color(0xFF1C2028),
          borderRadius: BorderRadius.circular(10),
          icon: const Icon(
            Icons.expand_more_rounded,
            size: 17,
            color: Color(0xFF6E7686),
          ),
          style: TextStyle(
            fontSize: 12,
            fontWeight: FontWeight.w600,
            color: const Color(0xFFD5DBE5),
          ),
          items: [
            for (final (key, text) in options)
              DropdownMenuItem<String>(
                value: key,
                child: Text(text, overflow: TextOverflow.ellipsis),
              ),
          ],
          onChanged: (v) {
            if (v != null && v != safe) onChanged(v);
          },
        ),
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
              selected
                  ? Icons.radio_button_checked
                  : Icons.radio_button_unchecked,
              size: 20,
              color: selected
                  ? const Color(0xFF2D6BFF)
                  : const Color(0xFF4A515E),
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
                    style: const TextStyle(
                      fontSize: 11,
                      color: Color(0xFF7A8290),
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

class _TransportCard extends StatelessWidget {
  const _TransportCard({
    required this.active,
    required this.icon,
    required this.title,
    required this.subtitle,
    required this.accent,
    required this.onTap,
    this.live = false,
  });

  /// 用户当前选中的传输方式
  final bool active;

  /// 这条链路此刻是否真的连着（由真实连接状态驱动，不由用户选择决定）
  final bool live;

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
        padding: const EdgeInsets.fromLTRB(10, 10, 10, 10),
        decoration: BoxDecoration(
          color: active
              ? accent.withValues(alpha: 0.15)
              : const Color(0xFF0D0F13),
          borderRadius: BorderRadius.circular(10),
          border: Border.all(
            color: live
                ? const Color(0xFF00B578)
                : (active ? accent : const Color(0xFF23272F)),
            width: (live || active) ? 2 : 1,
          ),
        ),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(
              children: [
                Icon(
                  icon,
                  size: 18,
                  color: active ? accent : const Color(0xFF7A8290),
                ),
                const Spacer(),
                // 实时连接指示：绿点 = 这条链路真的连着
                Container(
                  width: 7,
                  height: 7,
                  decoration: BoxDecoration(
                    color: live
                        ? const Color(0xFF00B578)
                        : const Color(0xFF2A2F3A),
                    shape: BoxShape.circle,
                  ),
                ),
              ],
            ),
            const SizedBox(height: 8),
            Text(
              title,
              maxLines: 1,
              overflow: TextOverflow.ellipsis,
              style: TextStyle(
                fontSize: 13,
                fontWeight: FontWeight.w600,
                color: active
                    ? const Color(0xFFE4E9F2)
                    : const Color(0xFFB9C1CE),
              ),
            ),
            const SizedBox(height: 2),
            Text(
              live ? '已连接' : subtitle,
              maxLines: 1,
              overflow: TextOverflow.ellipsis,
              style: TextStyle(
                fontSize: 10,
                color: live ? const Color(0xFF00B578) : const Color(0xFF6E7686),
              ),
            ),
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
            width: _rowLabelWidth,
            child: Text(
              label,
              style: const TextStyle(fontSize: 12, color: Color(0xFFB9C1CE)),
            ),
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
    Color(0xFF26B36B),
    Color(0xFF2D6BFF),
    Color(0xFF00B578),
    Color(0xFFFFB020),
    Color(0xFFE85D5D),
    Color(0xFFB98CFF),
  ];

  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 6),
      child: Row(
        children: [
          SizedBox(
            width: _rowLabelWidth,
            child: Text(
              label,
              style: const TextStyle(fontSize: 12, color: Color(0xFFB9C1CE)),
            ),
          ),
          Expanded(
            child: Wrap(
              spacing: 8,
              children: [
                for (final c in _palette)
                  GestureDetector(
                    onTap: () => onPick(c),
                    child: Container(
                      width: 24,
                      height: 24,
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

/// 飞鼠卡片里的紧凑按钮（重定位 / 一键回中）
class _MiniButton extends StatelessWidget {
  const _MiniButton({
    required this.icon,
    required this.label,
    required this.onTap,
  });

  final IconData icon;
  final String label;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    return OutlinedButton.icon(
      onPressed: onTap,
      icon: Icon(icon, size: 15),
      label: Text(label),
      style: OutlinedButton.styleFrom(
        foregroundColor: const Color(0xFF9FB3D9),
        side: const BorderSide(color: Color(0xFF2A2F3A)),
        padding: const EdgeInsets.symmetric(vertical: 9),
        textStyle: const TextStyle(fontSize: 12, fontWeight: FontWeight.w600),
        shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(8)),
      ),
    );
  }
}

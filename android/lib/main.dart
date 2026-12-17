import 'package:material_ui/material_ui.dart';
import 'package:flutter/services.dart';
import 'package:package_info_plus/package_info_plus.dart';

import 'pages/pad_page.dart';
import 'pages/splash_screen.dart';
import 'services/app_config.dart';
import 'services/app_settings.dart';
import 'services/audio_service.dart';
import 'services/ble_service.dart';
import 'services/debug_log.dart';
import 'services/hid_service.dart';
import 'services/native_bridge.dart';
import 'services/screen_mode.dart';
import 'services/transport_service.dart';

late final String appVersion;
late final String appVersionName;

/// 构建时间戳由构建脚本通过 `--dart-define=VOX_BUILD_TAG=...` 注入，
/// 与安装包文件名中的时间一致；未注入时界面只显示语义版本+构建号。
const String kBuildTag =
    String.fromEnvironment('VOX_BUILD_TAG', defaultValue: '');

void main() async {
  WidgetsFlutterBinding.ensureInitialized();
  // 默认竖屏；MAC 全屏触控板挂载后由 ScreenMode 切到左右横屏并随传感器切换。
  SystemChrome.setPreferredOrientations([DeviceOrientation.portraitUp]);
  // 调试日志环形缓冲常驻（App 内 Debug 模式打开时展示）
  DebugLog.instance.install();
  // 读取配置文件：决定正式版是否显示 Debug 入口
  await AppConfig.load();
  final pkg = await PackageInfo.fromPlatform();
  appVersionName = pkg.version;
  final baseVersion = "$appVersionName+${pkg.buildNumber}";
  appVersion = kBuildTag.isEmpty ? baseVersion : "$baseVersion ($kBuildTag)";
  BleService.instance;
  HidService.instance;
  AudioService.instance;
  AppSettings.instance.load();
  ScreenMode.attach();
  NativeBridge.instance.events.listen((evt) {
    if (evt['type'] == 'tcp') TransportService.instance.onTcpEvent(evt);
  });
  // 上次连过电脑的话，启动后自动连回去（失败就静默，不影响手动扫码/粘贴）
  TransportService.instance.autoReconnect();
  runApp(const VoxTapApp());
}

class VoxTapApp extends StatelessWidget {
  const VoxTapApp({super.key});

  @override
  Widget build(BuildContext context) {
    return MaterialApp(
      title: 'szVoxTap',
      debugShowCheckedModeBanner: false,
      theme: ThemeData(
        useMaterial3: true,
        brightness: Brightness.dark,
        colorScheme: ColorScheme.fromSeed(
          seedColor: const Color(0xFF2D6BFF),
          brightness: Brightness.dark,
        ),
        scaffoldBackgroundColor: const Color(0xFF0D0F13),
        appBarTheme: const AppBarTheme(
          backgroundColor: Color(0xFF0D0F13),
          foregroundColor: Color(0xFFE4E9F2),
          elevation: 0,
        ),
        snackBarTheme: const SnackBarThemeData(
          behavior: SnackBarBehavior.floating,
        ),
      ),
      home: const _AppShell(),
    );
  }
}

class _AppShell extends StatefulWidget {
  const _AppShell();

  @override
  State<_AppShell> createState() => _AppShellState();
}

class _AppShellState extends State<_AppShell> with WidgetsBindingObserver {
  bool _showPad = false;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    Future.delayed(const Duration(milliseconds: 1500), () {
      if (mounted) setState(() => _showPad = true);
    });
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    super.dispose();
  }

  /// 息屏/切后台回来：链路若被系统掐掉，这里自动连回去。
  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state != AppLifecycleState.resumed) return;
    ScreenMode.reapply();
    TransportService.instance.ensureConnected().catchError((_) {});
    // 回到前台时自动补齐基础服务：HID 注册 / BLE 广播 / TCP 重连。
    // 这里用静默模式：权限未授予时不弹框，避免打断用户当前操作（如扫码相机权限）。
    if (HidService.instance.enabled && !HidService.instance.registered) {
      HidService.instance.register(silent: true).catchError((_) {});
    }
    final ble = BleService.instance;
    if (ble.state == BleState.idle || ble.state == BleState.error) {
      ble.startAdvertising(silent: true).catchError((_) {});
    }
  }

  @override
  Widget build(BuildContext context) {
    if (!_showPad) return const SplashScreen();
    return const PadPage();
  }
}

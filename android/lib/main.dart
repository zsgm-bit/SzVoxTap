import 'package:material_ui/material_ui.dart';
import 'package:flutter/services.dart';
import 'package:package_info_plus/package_info_plus.dart';

import 'pages/pad_page.dart';
import 'pages/splash_screen.dart';
import 'services/app_config.dart';
import 'services/app_settings.dart';
import 'services/audio_service.dart';
import 'services/debug_log.dart';
import 'services/hid_service.dart';
import 'services/input_mode.dart';
import 'services/native_bridge.dart';
import 'services/screen_mode.dart';
import 'services/transport_service.dart';
import 'services/version_display.dart';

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
  appVersion = formatAppVersion(
    version: appVersionName,
    rawBuildNumber: pkg.buildNumber,
    buildTag: kBuildTag,
  );
  AudioService.instance;
  // 必须等偏好读完再应用启动默认项，否则会拿到硬编码默认值。
  await AppSettings.instance.load();
  // 恢复上次选的语音模式（如模式 1 输入法出字），避免重启回退到音频流。
  await AudioService.instance.restoreSavedMode();
  await applyBootDefaults();
  ScreenMode.attach();
  NativeBridge.instance.events.listen((evt) {
    if (evt['type'] == 'tcp') TransportService.instance.onTcpEvent(evt);
  });
  // 上次连过电脑的话，启动后自动连回去（失败就静默，不影响手动扫码/粘贴）
  TransportService.instance.autoReconnect();
  runApp(const VoxTapApp());
}

/// 冷启动按「设置 → 启动默认项」恢复 HID / 触控板 / 飞鼠。
///
/// 顺序很关键：`InputModeController.select(touchpad)` 在 HID 被关时会自动补开，
/// 所以最后再应用 HID 开关，避免用户的「HID 默认关闭」被底层补齐逻辑覆盖。
/// 飞鼠与触控板硬互斥，飞鼠优先（MAC 全屏模式禁止飞鼠）。
Future<void> applyBootDefaults() async {
  final s = AppSettings.instance;
  final air = s.bootAirMouseEnabled && InputModeController.airMouseAllowed;
  final mode = air
      ? InputMode.airmouse
      : (s.bootTouchpadEnabled ? InputMode.touchpad : InputMode.off);
  InputModeController.instance.select(mode);
  try {
    await HidService.instance.setEnabled(s.bootHidEnabled);
  } catch (e) {
    debugPrint('boot defaults: HID 开关应用失败: $e');
  }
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
    // 回到前台只做当前传输模式的恢复：默认网络模式走 TCP 重连；
    // 蓝牙模式（HID 注册 / BLE 广播）由蓝牙模式的保活定时器负责，
    // 非蓝牙模式下绝不触发任何蓝牙活动。
    TransportService.instance.ensureConnected().catchError((_) {});
  }

  @override
  Widget build(BuildContext context) {
    if (!_showPad) return const SplashScreen();
    return const PadPage();
  }
}

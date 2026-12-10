import 'package:material_ui/material_ui.dart';
import 'package:flutter/services.dart';
import 'package:package_info_plus/package_info_plus.dart';

import 'pages/pad_page.dart';
import 'pages/splash_screen.dart';
import 'services/app_settings.dart';
import 'services/audio_service.dart';
import 'services/ble_service.dart';
import 'services/hid_service.dart';
import 'services/native_bridge.dart';
import 'services/transport_service.dart';

late final String appVersion;

void main() async {
  WidgetsFlutterBinding.ensureInitialized();
  SystemChrome.setPreferredOrientations([DeviceOrientation.portraitUp]);
  final pkg = await PackageInfo.fromPlatform();
  appVersion = "${pkg.version}+${pkg.buildNumber}";
  BleService.instance;
  HidService.instance;
  AudioService.instance;
  AppSettings.instance.load();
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

class _AppShellState extends State<_AppShell> {
  bool _showPad = false;

  @override
  void initState() {
    super.initState();
    Future.delayed(const Duration(milliseconds: 1500), () {
      if (mounted) setState(() => _showPad = true);
    });
  }

  @override
  Widget build(BuildContext context) {
    if (!_showPad) return const SplashScreen();
    return const PadPage();
  }
}

import 'package:material_ui/material_ui.dart';

/// szVoxTap 简洁启动屏：
/// - 深色背景（与 Android 原生 launch_background 完全一致，无白闪）
/// - 中心 Logo（两条横线 + 中间声控方块，与原生 drawable 一致）
/// - 1.2 秒轻微缩放 + 淡入动画后淡出
class SplashScreen extends StatefulWidget {
  const SplashScreen({super.key});

  @override
  State<SplashScreen> createState() => _SplashScreenState();
}

class _SplashScreenState extends State<SplashScreen>
    with SingleTickerProviderStateMixin {
  late final AnimationController _ctrl;
  late final Animation<double> _scale;
  late final Animation<double> _fade;

  @override
  void initState() {
    super.initState();
    _ctrl = AnimationController(
        vsync: this, duration: const Duration(milliseconds: 1200));
    _scale = CurvedAnimation(parent: _ctrl, curve: Curves.easeOut)
        .drive(Tween<double>(begin: 0.85, end: 1.0));
    _fade = CurvedAnimation(parent: _ctrl, curve: Curves.easeOut)
        .drive(Tween<double>(begin: 0.0, end: 1.0));
    _ctrl.forward();
  }

  @override
  void dispose() {
    _ctrl.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      backgroundColor: const Color(0xFF0D0F13),
      body: FadeTransition(
        opacity: _fade,
        child: ScaleTransition(
          scale: _scale,
          child: const Center(child: _LogoMark()),
        ),
      ),
    );
  }
}

/// 与桌面图标同一张图（ic_launcher.png），下方带产品名
class _LogoMark extends StatelessWidget {
  const _LogoMark();

  @override
  Widget build(BuildContext context) {
    return Column(
      mainAxisSize: MainAxisSize.min,
      children: [
        ClipRRect(
          borderRadius: BorderRadius.circular(22),
          child: Image.asset(
            'assets/ic_launcher.png',
            width: 108,
            height: 108,
            fit: BoxFit.contain,
            filterQuality: FilterQuality.high,
          ),
        ),
        const SizedBox(height: 22),
        const Text(
          'szVoxTap',
          style: TextStyle(
            fontSize: 16,
            fontWeight: FontWeight.w600,
            color: Color(0xFF6E7686),
            letterSpacing: 2,
          ),
        ),
      ],
    );
  }
}

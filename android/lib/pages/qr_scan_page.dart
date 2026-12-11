import 'package:material_ui/material_ui.dart';
import 'package:flutter/services.dart';
import 'package:mobile_scanner/mobile_scanner.dart';

import '../services/transport_service.dart';

/// 全屏扫码连接：扫到连接码/配对链接后直接连电脑。
/// 画面模糊时会自动逐级放大，直到识别成功。
class QrScanPage extends StatefulWidget {
  const QrScanPage({super.key});

  @override
  State<QrScanPage> createState() => _QrScanPageState();
}

class _QrScanPageState extends State<QrScanPage> {
  final _controller = MobileScannerController(
    autoStart: false,
    detectionSpeed: DetectionSpeed.normal,
    // 电脑屏幕上的二维码模块很小，用 1080p 取景才扫得动
    cameraResolution: const Size(1920, 1080),
    formats: const [BarcodeFormat.qrCode],
  );

  bool _handled = false;
  bool _torchOn = false;

  @override
  void initState() {
    super.initState();
    _startCamera();
  }

  /// 相机启动失败时（偶发 controllerUninitialized / 相机被占用）重试一次
  Future<void> _startCamera() async {
    if (!mounted) return;
    try {
      await _controller.start();
      debugPrint('scan: camera started');
      if (mounted) setState(() {});
    } catch (e) {
      debugPrint('scan: camera start failed -> $e');
      await Future.delayed(const Duration(milliseconds: 600));
      if (!mounted) return;
      try {
        await _controller.start();
          if (mounted) setState(() {});
      } catch (e2) {
        debugPrint('scan: camera retry failed -> $e2');
      }
    }
  }

  /// 放大档位（0..1，插件内部归一化到相机变焦范围）。
  /// 只在"识别到码但内容不完整/不匹配"时逐级放大，不做定时变焦，
  /// 否则画面长期处于放大状态反而扫不到。
  static const _zoomSteps = <double>[0.0, 0.18, 0.32, 0.45];
  int _zoomIndex = 0;

  bool _isVoxTapCode(String v) =>
      v.startsWith('szvoxtap://connect') ||
      (v.startsWith('http') && v.contains('/pair'));

  void _bumpZoom() {
    if (_zoomIndex >= _zoomSteps.length - 1) return;
    _zoomIndex++;
    _controller.setZoomScale(_zoomSteps[_zoomIndex]).catchError((_) {});
    debugPrint('scan: bump zoom -> ${_zoomSteps[_zoomIndex]}');
  }

  void _resetZoom() {
    _zoomIndex = 0;
    _controller.setZoomScale(0.0).catchError((_) {});
  }

  Future<void> _onDetect(BarcodeCapture capture) async {
    if (_handled) return;
    final barcode = capture.barcodes.firstOrNull;
    final value = barcode?.rawValue ?? '';
    debugPrint('scan: detected raw="${barcode?.rawValue}" fmt=${barcode?.format}');

    if (value.isEmpty || !_isVoxTapCode(value)) {
      // 认到了码但内容不完整/不匹配 → 可能是模糊 → 自动放大再试
      _bumpZoom();
      return;
    }

    _handled = true;
    HapticFeedback.mediumImpact();
    if (mounted) setState(() {});

    // 等真正连上再返回，避免"扫完好像没反应"
    final ok = await TransportService.instance.connectAndWait(value);

    if (!mounted) return;
    if (ok) {
      Navigator.of(context).pop(value);
    } else {
      _handled = false;
      setState(() {});
      ScaffoldMessenger.of(context).showSnackBar(
        const SnackBar(
          content: Text('连接失败：请确认电脑端伴生应用已启动，且手机与电脑在同一网络'),
          backgroundColor: Color(0xFFE85D5D),
        ),
      );
      _resetZoom();
    }
  }

  @override
  void dispose() {
    _controller.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      backgroundColor: Colors.black,
      body: Stack(
        fit: StackFit.expand,
        children: [
          MobileScanner(
            controller: _controller,
            fit: BoxFit.cover,
            onDetect: _onDetect,
            errorBuilder: (context, error, child) => const Center(
              child: Text(
                '相机不可用，请在系统设置里允许相机权限',
                style: TextStyle(color: Colors.white70, fontSize: 14),
              ),
            ),
          ),

          // 中央：四角绿色扫码框 + 提示（原型 05 的结构）
          Center(
            child: Column(
              mainAxisSize: MainAxisSize.min,
              children: [
                SizedBox(
                  width: 180,
                  height: 180,
                  child: Stack(
                    children: [
                      _corner(Alignment.topLeft, true, true),
                      _corner(Alignment.topRight, true, false),
                      _corner(Alignment.bottomLeft, false, true),
                      _corner(Alignment.bottomRight, false, false),
                    ],
                  ),
                ),
                const SizedBox(height: 20),
                const Text(
                  '将电脑端二维码放入框内，自动识别连接',
                  style: TextStyle(color: Color(0xFF8A93A3), fontSize: 11.5),
                ),
              ],
            ),
          ),

          // 底部：补光 / 关闭（长按补光切换摄像头）
          Positioned(
            bottom: 36,
            left: 0,
            right: 0,
            child: Row(
              mainAxisAlignment: MainAxisAlignment.center,
              children: [
                _RoundAction(
                  icon: _torchOn ? Icons.flash_on_rounded : Icons.tips_and_updates_outlined,
                  onTap: () async {
                    if (!_controller.value.isInitialized) return;
                    try {
                      await _controller.toggleTorch();
                      if (mounted) setState(() => _torchOn = !_torchOn);
                    } catch (_) {}
                  },
                  onLongPress: () async {
                    if (!_controller.value.isInitialized) return;
                    try {
                      await _controller.switchCamera();
                    } catch (_) {}
                  },
                ),
                const SizedBox(width: 24),
                _RoundAction(
                  icon: Icons.close_rounded,
                  onTap: () => Navigator.of(context).pop(),
                ),
              ],
            ),
          ),

          if (_handled)
            Container(
              color: Colors.black.withValues(alpha: 0.65),
              child: const Center(
                child: Column(
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    CircularProgressIndicator(color: Color(0xFF00B578)),
                    SizedBox(height: 14),
                    Text('正在连接电脑…',
                        style: TextStyle(color: Colors.white70, fontSize: 13)),
                  ],
                ),
              ),
            ),
        ],
      ),
    );
  }
}

Widget _corner(Alignment alignment, bool top, bool left) {
  return Align(
    alignment: alignment,
    child: Container(
      width: 30,
      height: 30,
      decoration: BoxDecoration(
        border: Border(
          top: top ? const BorderSide(color: Color(0xFF26B36B), width: 2) : BorderSide.none,
          bottom: !top ? const BorderSide(color: Color(0xFF26B36B), width: 2) : BorderSide.none,
          left: left ? const BorderSide(color: Color(0xFF26B36B), width: 2) : BorderSide.none,
          right: !left ? const BorderSide(color: Color(0xFF26B36B), width: 2) : BorderSide.none,
        ),
      ),
    ),
  );
}

class _RoundAction extends StatelessWidget {
  const _RoundAction({required this.icon, required this.onTap, this.onLongPress});

  final IconData icon;
  final VoidCallback onTap;
  final VoidCallback? onLongPress;

  @override
  Widget build(BuildContext context) {
    return GestureDetector(
      onTap: onTap,
      onLongPress: onLongPress,
      child: Container(
        width: 46,
        height: 46,
        decoration: BoxDecoration(
          color: const Color(0xFF171B22),
          shape: BoxShape.circle,
          border: Border.all(color: const Color(0xFF2A2F3A)),
        ),
        child: Icon(icon, size: 20, color: const Color(0xFF9AA3B2)),
      ),
    );
  }
}

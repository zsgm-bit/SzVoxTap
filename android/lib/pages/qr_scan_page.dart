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
  bool _started = false;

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
      _started = true;
      debugPrint('scan: camera started');
      if (mounted) setState(() {});
    } catch (e) {
      debugPrint('scan: camera start failed -> $e');
      await Future.delayed(const Duration(milliseconds: 600));
      if (!mounted) return;
      try {
        await _controller.start();
        _started = true;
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

          // 顶部：关闭 / 补光
          Positioned(
            top: 0,
            left: 0,
            right: 0,
            child: SafeArea(
              child: Padding(
                padding: const EdgeInsets.symmetric(horizontal: 8),
                child: Row(
                  children: [
                    IconButton(
                      icon: const Icon(Icons.close_rounded,
                          color: Colors.white, size: 26),
                      onPressed: () => Navigator.of(context).pop(),
                    ),
                    const Spacer(),
                    IconButton(
                      icon: Icon(
                        _torchOn ? Icons.flash_on_rounded : Icons.flash_off_rounded,
                        color: Colors.white,
                        size: 24,
                      ),
                      onPressed: () async {
                        if (!_controller.value.isInitialized) return;
                        try {
                          await _controller.toggleTorch();
                          if (mounted) setState(() => _torchOn = !_torchOn);
                        } catch (_) {}
                      },
                    ),
                    IconButton(
                      icon: const Icon(Icons.cameraswitch_rounded,
                          color: Colors.white, size: 24),
                      onPressed: () async {
                        if (!_controller.value.isInitialized) return;
                        try {
                          await _controller.switchCamera();
                        } catch (_) {}
                      },
                    ),
                  ],
                ),
              ),
            ),
          ),

          // 底部提示
          Positioned(
            bottom: 36,
            left: 0,
            right: 0,
            child: Center(
              child: Container(
                padding:
                    const EdgeInsets.symmetric(horizontal: 16, vertical: 9),
                decoration: BoxDecoration(
                  color: Colors.black.withValues(alpha: 0.45),
                  borderRadius: BorderRadius.circular(20),
                ),
                child: const Text(
                  '对准电脑屏幕上的二维码，自动连接',
                  style: TextStyle(color: Colors.white70, fontSize: 12.5),
                ),
              ),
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

import 'package:material_ui/material_ui.dart';
import 'package:flutter/services.dart';
import 'package:mobile_scanner/mobile_scanner.dart';

import '../services/screen_mode.dart';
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
    // 由 MobileScanner 挂载后自动启动（autoStart），不再在父页面 initState
    // 里提前 start——插件的 debug 逻辑会在挂载时先 force stop 一次，手动
    // 提前启动会与之竞态导致黑屏/无画面。
    autoStart: true,
    detectionSpeed: DetectionSpeed.normal,
    // 电脑屏幕上的二维码模块很小，用 1080p 取景才扫得动。
    // useNewCameraSelector 走 CameraX ResolutionSelector（找不到 1080p 时
    // 自动退到最接近的可用档位），而不是旧的 setTargetResolution —— 后者在
    // 部分机型上找不到匹配分辨率会直接让相机启动失败/黑屏。
    cameraResolution: const Size(1920, 1080),
    useNewCameraSelector: true,
    formats: const [BarcodeFormat.qrCode],
  );

  bool _handled = false;
  bool _torchOn = false;
  bool _autoRetried = false;
  String? _lastLoggedError;

  @override
  void initState() {
    super.initState();
    // 扫码页属于二级页面：期间锁定竖屏并恢复系统栏
    ScreenMode.pushOverlay();
    _controller.addListener(_onCameraState);
  }

  @override
  void dispose() {
    _controller.removeListener(_onCameraState);
    ScreenMode.popOverlay();
    _controller.dispose();
    super.dispose();
  }

  void _onCameraState() {
    final err = _controller.value.error;
    final text = err?.toString();
    if (text != _lastLoggedError) {
      _lastLoggedError = text;
      if (err != null) {
        debugPrint('scan: camera error -> $text');
        // 相机被占用 / 启动竞态在非 debug 包上更常见，自动重试一次再交给用户手动重试。
        if (!_autoRetried) {
          _autoRetried = true;
          Future.delayed(const Duration(milliseconds: 600), () {
            if (mounted) _retryCamera();
          });
        }
      } else if (_controller.value.isRunning) {
        debugPrint('scan: camera started');
      }
      if (mounted) setState(() {});
    }
  }

  /// 相机启动失败（偶发相机被占用 / 启动竞态）时手动重试
  Future<void> _retryCamera() async {
    if (_controller.value.isRunning) return;
    debugPrint('scan: retry camera…');
    try {
      await _controller.stop();
    } catch (_) {}
    await Future.delayed(const Duration(milliseconds: 300));
    if (!mounted) return;
    try {
      await _controller.start();
      if (mounted) setState(() {});
    } catch (e) {
      debugPrint('scan: retry failed -> $e');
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
            errorBuilder: (context, error, child) {
              final detail = error.errorDetails?.message ?? '';
              final message =
                  error.errorCode == MobileScannerErrorCode.permissionDenied
                      ? '未获得相机权限，请在系统设置里允许相机权限'
                      : '相机不可用：${error.errorCode.name}'
                          '${detail.isEmpty ? '' : '\n$detail'}';
              return Center(
                child: Padding(
                  padding: const EdgeInsets.symmetric(horizontal: 28),
                  child: Column(
                    mainAxisSize: MainAxisSize.min,
                    children: [
                      const Icon(Icons.no_photography_outlined,
                          color: Colors.white54, size: 36),
                      const SizedBox(height: 12),
                      Text(
                        message,
                        textAlign: TextAlign.center,
                        style: const TextStyle(
                            color: Colors.white70, fontSize: 13, height: 1.5),
                      ),
                      if (_autoRetried)
                        const Padding(
                          padding: EdgeInsets.only(top: 8),
                          child: Text(
                            '已自动重试一次；若仍失败请检查相机权限，或关闭其它占用相机的应用',
                            textAlign: TextAlign.center,
                            style: TextStyle(
                                color: Color(0xFF8A93A3),
                                fontSize: 11,
                                height: 1.4),
                          ),
                        ),
                      const SizedBox(height: 12),
                      OutlinedButton(
                        onPressed: _retryCamera,
                        child: const Text('重试'),
                      ),
                    ],
                  ),
                ),
              );
            },
          ),

          // 中央：四角绿色扫码框 + 提示（原型 05 的结构）；相机报错时隐藏
          ValueListenableBuilder<MobileScannerState>(
            valueListenable: _controller,
            builder: (context, state, _) {
              if (state.error != null) return const SizedBox.shrink();
              return Center(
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
                      style:
                          TextStyle(color: Color(0xFF8A93A3), fontSize: 11.5),
                    ),
                  ],
                ),
              );
            },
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

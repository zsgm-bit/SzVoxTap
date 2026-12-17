import 'link_quality.dart';

/// 手机侧指针帧序号与累计位移快照（弱网「缓存校验 + 快照重同步」用）。
///
/// 每个 move 增量经 [stamp] 登记后得到 `{ps, ax, ay}`：
/// - `ps`：本会话内单调递增的指针帧序号（迟到/乱序判定）；
/// - `ax/ay`：会话开始以来所有 move 增量的累计值（快照对齐用）。
///
/// 丢包时**不重传**：下一帧带来的 `ax/ay` 会让电脑端发现自己的累加值与快照
/// 存在缺口，直接把基线对齐到快照即可，历史增量绝不回放（回放会造成光标跳变）。
class PointerFrame {
  int _seq = 0;
  int _accX = 0;
  int _accY = 0;

  int get seq => _seq;
  int get accX => _accX;
  int get accY => _accY;

  /// 重连 / 指针暂停恢复时归零，避免旧累计值污染新会话。
  void reset() {
    _seq = 0;
    _accX = 0;
    _accY = 0;
  }

  /// 登记一条 move 增量，返回随输入包下发的快照字段。
  Map<String, int> stamp(int dx, int dy) {
    _seq++;
    _accX += dx;
    _accY += dy;
    return {'ps': _seq, 'ax': _accX, 'ay': _accY};
  }
}

/// 弱网档的指针节奏参数（纯 Dart，便于单测）。
///
/// 原则：**位移总量守恒**——降频只是把多次增量合并成一包，不做插值/丢弃。
/// 触控板与飞鼠的底层本来就按节拍累积余量，把节拍拉长即可天然合并。
class WeakNetPacing {
  WeakNetPacing._();

  static const int goodFlushMs = 8;
  static const int weakFlushMs = 24;    // ~42Hz（原 8ms≈125Hz），包数降到约 1/3
  static const int goodAirSendMs = 10;  // 100Hz
  static const int weakAirSendMs = 30;  // ~33Hz

  /// 电脑端抖动缓冲窗口（毫秒）：只吸收到达抖动，位移总量不变。
  static const int jitterBufferMs = 30;

  static int flushIntervalMs(LinkQuality q) =>
      q == LinkQuality.weak ? weakFlushMs : goodFlushMs;

  static int airSendMs(LinkQuality q) =>
      q == LinkQuality.weak ? weakAirSendMs : goodAirSendMs;

  static bool weakMode(LinkQuality q) => q == LinkQuality.weak;
}

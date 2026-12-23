import 'dart:async';

import 'package:flutter/foundation.dart';

import 'native_bridge.dart';

/// 局域网发现到的电脑（参考 LocalSend 的 UDP 广播/多播发现）。
class DiscoveredHost {
  const DiscoveredHost({
    required this.id,
    required this.name,
    required this.host,
    required this.port,
    required this.code,
  });

  final String id;
  final String name;
  final String host;
  final int port;
  final String code;

  bool get canConnect => code.isNotEmpty && host.isNotEmpty;

  String get address => port > 0 ? '$host:$port' : host;

  factory DiscoveredHost.fromMap(Map<String, dynamic> map) => DiscoveredHost(
        id: (map['id'] ?? '').toString(),
        name: (map['name'] ?? '').toString(),
        host: (map['host'] ?? '').toString(),
        port: map['port'] is num ? (map['port'] as num).toInt() : 5005,
        code: (map['code'] ?? '').toString(),
      );

  @override
  bool operator ==(Object other) =>
      other is DiscoveredHost &&
      other.id == id &&
      other.name == name &&
      other.host == host &&
      other.port == port &&
      other.code == code;

  @override
  int get hashCode => Object.hash(id, name, host, port, code);
}

/// 从原生事件负载里解析电脑列表（过滤掉手机自己的宣告与其他类型事件）。
List<DiscoveredHost> parseDiscoveredPcList(Map<String, dynamic> evt) {
  if (evt['type'] != 'discovery') return const [];
  final raw = evt['peers'];
  if (raw is! List) return const [];
  final out = <DiscoveredHost>[];
  for (final item in raw) {
    if (item is! Map) continue;
    final map = item.map((k, v) => MapEntry(k.toString(), v));
    if ((map['kind'] ?? 'pc').toString() != 'pc') continue;
    final host = DiscoveredHost.fromMap(map);
    if (host.id.isEmpty || host.code.isEmpty) continue;
    out.add(host);
  }
  return out;
}

/// 手机侧局域网发现服务：订阅原生事件流，暴露实时电脑列表。
class LanDiscoveryService extends ChangeNotifier {
  LanDiscoveryService._() {
    _sub = NativeBridge.instance.events.listen((evt) {
      final list = parseDiscoveredPcList(evt);
      bool same = list.length == _hosts.length;
      if (same) {
        for (var i = 0; i < list.length; i++) {
          if (list[i] != _hosts[i]) {
            same = false;
            break;
          }
        }
      }
      if (same) return;
      _hosts = list;
      notifyListeners();
    });
  }

  static final LanDiscoveryService instance = LanDiscoveryService._();

  StreamSubscription<Map<String, dynamic>>? _sub;
  List<DiscoveredHost> _hosts = const [];

  List<DiscoveredHost> get hosts => _hosts;

  /// 手动刷新：立刻广播 + 主动探测。
  Future<void> rescan() async {
    try {
      await NativeBridge.instance.invoke<void>('discovery.rescan');
    } catch (_) {
      // 原生未就绪时忽略
    }
  }

  Future<void> start() async {
    try {
      await NativeBridge.instance.invoke<void>('discovery.start');
    } catch (_) {}
  }

  Future<void> stop() async {
    try {
      await NativeBridge.instance.invoke<void>('discovery.stop');
    } catch (_) {}
  }

  @override
  void dispose() {
    _sub?.cancel();
    super.dispose();
  }
}

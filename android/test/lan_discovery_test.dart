import 'package:flutter_test/flutter_test.dart';
import 'package:szvoxtap_app/services/lan_discovery.dart';
import 'package:szvoxtap_app/services/transport_service.dart';

void main() {
  test('解析局域网发现事件中的电脑列表', () {
    final list = parseDiscoveredPcList({
      'type': 'discovery',
      'peers': [
        {
          'id': 'pc-1',
          'kind': 'pc',
          'name': 'DESKTOP-A',
          'host': '192.168.1.8',
          'port': 5005,
          'code': 'szvoxtap://connect?host=192.168.1.8&port=5005&token=abc',
        },
        {
          'id': 'phone-1',
          'kind': 'phone',
          'name': 'OTHER-PHONE',
          'host': '192.168.1.9',
          'port': 5005,
          'code': '',
        },
        {'id': 'bad', 'kind': 'pc', 'name': 'NO-CODE', 'host': '', 'code': ''},
      ],
    });
    expect(list.length, 1);
    expect(list.first.name, 'DESKTOP-A');
    expect(list.first.host, '192.168.1.8');
    expect(list.first.address, '192.168.1.8:5005');
    expect(list.first.canConnect, isTrue);
  });

  test('非发现事件返回空列表', () {
    expect(parseDiscoveredPcList({'type': 'tcp', 'state': 'connected'}), isEmpty);
  });

  test('pong 超时阈值收紧到 200ms', () {
    expect(TransportService.pingTimeoutMs, 200);
  });
}

import 'dart:convert';
import 'dart:typed_data';

/// 与 win/voxtap_win/protocol.py 完全一致的封包实现。
class PacketType {
  static const int text = 0x01;
  static const int audioOpus = 0x02;
  static const int audioPcm = 0x03;
  static const int ctrl = 0x04;
  static const int macro = 0x05;
  static const int ack = 0x06;
}

Uint8List packPacket(int type, int seq, [List<int> payload = const []]) {
  final data = Uint8List(8 + payload.length);
  final view = ByteData.view(data.buffer);
  data[0] = 0x56; // 'V'
  data[1] = 0x58; // 'X'
  data[2] = 1; // VER
  data[3] = type & 0xFF;
  view.setUint16(4, seq & 0xFFFF, Endian.little);
  view.setUint16(6, payload.length, Endian.little);
  data.setRange(8, 8 + payload.length, payload);
  return data;
}

Uint8List packCtrl(Map<String, dynamic> body, {int seq = 0}) {
  final bytes = utf8.encode(jsonEncode(body));
  return packPacket(PacketType.ctrl, seq, bytes);
}

Uint8List packText(String text, {int seq = 0}) {
  return packPacket(PacketType.text, seq, utf8.encode(text));
}

Uint8List packMacro(String name, {int seq = 0}) {
  return packPacket(PacketType.macro, seq, utf8.encode(name));
}

Uint8List packOpus(Uint8List frame, {required int seq}) {
  return packPacket(PacketType.audioOpus, seq, frame);
}

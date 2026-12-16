import 'dart:convert';

import 'package:flutter/services.dart';
import 'package:material_ui/material_ui.dart';
import 'package:shared_preferences/shared_preferences.dart';

import '../services/ble_service.dart';
import '../services/hid_service.dart';

/// 一个宏按键：hidKey 为空时走 BLE 的 MACRO 包（需要电脑侧行为）。
class MacroAction {
  const MacroAction({
    required this.id,
    required this.label,
    this.hidKey,
  });

  final String id;
  final String label;
  final String? hidKey;

  Map<String, dynamic> toJson() => {'id': id, 'label': label, 'hid': hidKey};

  factory MacroAction.fromJson(Map<String, dynamic> json) => MacroAction(
        id: json['id'] as String? ?? 'approve',
        label: json['label'] as String? ?? '宏',
        hidKey: json['hid'] as String?,
      );
}

const List<MacroAction> defaultMacros = [
  MacroAction(id: 'approve', label: '批准', hidKey: 'approve'),
  MacroAction(id: 'esc', label: 'Esc', hidKey: 'esc'),
  MacroAction(id: 'delete', label: '删除', hidKey: 'delete'),
  MacroAction(id: 'tab', label: 'Tab', hidKey: 'tab'),
  MacroAction(id: 'newline', label: '换行', hidKey: 'newline'),
  MacroAction(id: 'submit', label: '提交', hidKey: 'submit'),
  MacroAction(id: 'smart', label: '智能整理', hidKey: null),
];

class MacroPad extends StatefulWidget {
  const MacroPad({super.key});

  @override
  State<MacroPad> createState() => MacroPadState();
}

class MacroPadState extends State<MacroPad> {
  static const String _prefsKey = 'macros.v1';

  final List<MacroAction> _macros = List.of(defaultMacros);
  bool _loaded = false;

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    try {
      final prefs = await SharedPreferences.getInstance();
      final raw = prefs.getString(_prefsKey);
      if (raw != null && raw.isNotEmpty) {
        final list = (jsonDecode(raw) as List)
            .map((item) => MacroAction.fromJson(item as Map<String, dynamic>))
            .toList();
        if (list.isNotEmpty) {
          setState(() {
            _macros
              ..clear()
              ..addAll(list);
          });
        }
      }
    } catch (_) {
      // 读取失败就用默认宏
    } finally {
      if (mounted) {
        setState(() => _loaded = true);
      }
    }
  }

  Future<void> _save() async {
    try {
      final prefs = await SharedPreferences.getInstance();
      await prefs.setString(
          _prefsKey, jsonEncode(_macros.map((m) => m.toJson()).toList()));
    } catch (_) {
      // 忽略持久化失败
    }
  }

  Future<void> _trigger(MacroAction macro) async {
    HapticFeedback.lightImpact();
    if (macro.hidKey != null) {
      final ok = await HidService.instance.macroKey(macro.hidKey!);
      if (!ok) {
        await BleService.instance.sendMacro(macro.id);
      }
    } else {
      await BleService.instance.sendMacro(macro.id);
    }
  }

  Future<void> _edit(MacroAction macro) async {
    final controller = TextEditingController(text: macro.label);
    final result = await showDialog<String>(
      context: context,
      builder: (context) => AlertDialog(
        title: Text('修改「${macro.id}」的显示名'),
        content: TextField(
          controller: controller,
          autofocus: true,
          decoration: const InputDecoration(labelText: '显示名'),
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(context),
            child: const Text('取消'),
          ),
          FilledButton(
            onPressed: () => Navigator.pop(context, controller.text.trim()),
            child: const Text('保存'),
          ),
        ],
      ),
    );
    if (result != null && result.isNotEmpty) {
      final index = _macros.indexWhere((item) => item.id == macro.id);
      if (index >= 0) {
        setState(() {
          _macros[index] = MacroAction(
            id: macro.id,
            label: result,
            hidKey: macro.hidKey,
          );
        });
        await _save();
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    return AnimatedBuilder(
      animation: HidService.instance,
      builder: (context, _) {
        return GridView.count(
          shrinkWrap: true,
          crossAxisCount: 4,
          mainAxisSpacing: 8,
          crossAxisSpacing: 8,
          childAspectRatio: 2.1,
          physics: const NeverScrollableScrollPhysics(),
          children: [
            for (final macro in _macros)
              GestureDetector(
                onTap: () => _trigger(macro),
                onLongPress: () => _edit(macro),
                child: Container(
                  alignment: Alignment.center,
                  decoration: BoxDecoration(
                    color: const Color(0xFF1C2027),
                    borderRadius: BorderRadius.circular(14),
                    border: Border.all(color: const Color(0xFF2C323D)),
                  ),
                  child: Text(
                    _loaded ? macro.label : '…',
                    style: const TextStyle(
                      fontSize: 14,
                      fontWeight: FontWeight.w600,
                      color: Color(0xFFD5DBE5),
                    ),
                  ),
                ),
              ),
          ],
        );
      },
    );
  }
}

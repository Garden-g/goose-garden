import 'dart:convert';

/// 校验并复制手机待办；保留id/完成状态，最多50条/每条80码点；不合法时抛FormatException。
List<Map<String, dynamic>> normalizeTodos(List<Map<String, dynamic>> rows) {
  if (rows.length > 50) throw const FormatException('最多保留50条待办');
  final ids = <String>{};
  return rows.map((row) {
    final id = row['id'], value = row['text'], done = row['done'];
    if (id is! String ||
        id.isEmpty ||
        !ids.add(id) ||
        value is! String ||
        done is! bool) {
      throw const FormatException('待办数据不完整');
    }
    final text = value.trim();
    if (text.isEmpty ||
        text.runes.length > 80 ||
        utf8.encode(text).length > 320 ||
        text.runes.any((c) => c < 32 || (c >= 127 && c <= 159)) ||
        utf8.decode(utf8.encode(text)) != text) {
      throw const FormatException('待办请填写1～80个字，不要包含换行或控制字符');
    }
    return <String, dynamic>{'id': id, 'text': text, 'done': done};
  }).toList();
}

/// 编码板端未完成清单；参数为完整手机列表，返回版本/数量/16位长度/UTF8帧；校验失败抛FormatException。
List<int> encodeTodos(List<Map<String, dynamic>> rows) {
  final active = normalizeTodos(
    rows,
  ).where((row) => row['done'] == false).toList();
  final bytes = <int>[1, active.length];
  for (final row in active) {
    final text = utf8.encode(row['text'] as String);
    bytes.addAll([text.length & 255, text.length >> 8, ...text]);
  }
  return bytes;
}

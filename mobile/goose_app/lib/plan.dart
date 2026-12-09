import 'dart:convert';
import 'dart:typed_data';

const serviceUuid = 'f06c0001-8f8c-4b98-a1d0-0d8a33ef00a1';
const rxUuid = 'f06c0002-8f8c-4b98-a1d0-0d8a33ef00a1';
const txUuid = 'f06c0003-8f8c-4b98-a1d0-0d8a33ef00a1';
const weekNames = ['周一', '周二', '周三', '周四', '周五', '周六', '周日'];
typedef WeekPlan = List<List<String>>;

/// 计算与设备一致的 FNV-1a；bytes 为任意字节列表，返回无符号32位整数，无预期异常。
int planHash(List<int> bytes) {
  var hash = 2166136261;
  for (final byte in bytes) {
    hash = ((hash ^ byte) * 16777619) & 0xffffffff;
  }
  return hash;
}

/// 验证一个产品名；空白、控制字符或超长抛 FormatException；不修改输入。
void validateName(String name) {
  if (name.trim().isEmpty ||
      name.runes.length > 16 ||
      utf8.encode(name).length > 48 ||
      name.runes.any((c) => c < 32 || (c >= 127 && c <= 159))) {
    throw const FormatException('名称需为 1–16 个字符，不含换行或控制字符');
  }
}

/// 编码周一到周日完整计划；非法周数/步数/名称抛 FormatException，返回可分包传输的字节。
Uint8List encodePlan(WeekPlan plan) {
  if (plan.length != 7) {
    throw const FormatException('计划必须包含完整七天');
  }
  final result = <int>[1];
  for (final day in plan) {
    if (day.length > 6) {
      throw const FormatException('每晚最多 6 步');
    }
    result.add(day.length);
    for (final name in day) {
      validateName(name);
      final bytes = utf8.encode(name);
      result.addAll([bytes.length, ...bytes]);
    }
  }
  return Uint8List.fromList(result);
}

/// 解码设备保存的数据；截断、尾随数据、非法UTF-8抛 FormatException，返回独立可编辑列表。
WeekPlan decodePlan(List<int> bytes) {
  if (bytes.length < 8 || bytes.length > 2066 || bytes[0] != 1) {
    throw const FormatException('计划版本或长度不支持');
  }
  var pos = 1;
  final result = <List<String>>[];
  for (var day = 0; day < 7; day++) {
    if (pos >= bytes.length) {
      throw const FormatException('计划不完整');
    }
    final count = bytes[pos++];
    if (count > 6) {
      throw const FormatException('步骤数量超出上限');
    }
    final names = <String>[];
    for (var i = 0; i < count; i++) {
      if (pos >= bytes.length) {
        throw const FormatException('计划不完整');
      }
      final length = bytes[pos++];
      if (length == 0 || length > 48 || pos + length > bytes.length) {
        throw const FormatException('名称长度无效');
      }
      final name = utf8.decode(bytes.sublist(pos, pos + length));
      validateName(name);
      names.add(name);
      pos += length;
    }
    result.add(names);
  }
  if (pos != bytes.length) {
    throw const FormatException('计划包含多余数据');
  }
  return result;
}

/// 字节编码为小写十六进制字符串；无副作用，无预期异常。
String hexEncode(List<int> bytes) =>
    bytes.map((n) => n.toRadixString(16).padLeft(2, '0')).join();

/// 十六进制解码；奇数位/非法字符抛 FormatException，返回字节列表。
List<int> hexDecode(String hex) {
  if (hex.length.isOdd || !RegExp(r'^[0-9a-f]*$').hasMatch(hex)) {
    throw const FormatException('设备回包格式无效');
  }
  return [
    for (var i = 0; i < hex.length; i += 2)
      int.parse(hex.substring(i, i + 2), radix: 16),
  ];
}

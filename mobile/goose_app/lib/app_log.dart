import 'dart:io';
import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';
import 'package:path_provider/path_provider.dart';

/// App 应用专属目录中的开发日志；仅记录状态/字节数，不记录护肤名称或扫描到的其他蓝牙设备。
class AppLog {
  static File? _file;
  static Future<void> _tail = Future.value();

  /// 创建应用专属目录中的日志文件；文件系统异常由调用方启动流程处理。
  static Future<void> initialize() async {
    if (Platform.isAndroid) {
      final path = await const MethodChannel(
        'goose/platform',
      ).invokeMethod<String>('diagnosticLogPath');
      if (path == null) {
        throw const FileSystemException('Diagnostic log path unavailable');
      }
      _file = File(path);
    } else {
      final directory = await getApplicationSupportDirectory();
      _file = File('${directory.path}/goose-app.log');
    }
    if (await _file!.exists() && await _file!.length() > 512000) {
      await _file!.writeAsString('Log rotated\n');
    }
    write('APP_START');
  }

  /// 顺序写入一条不含敏感数据的状态消息；I/O失败仅输出调试日志，不阻断蓝牙任务。
  static void write(String message) {
    final line = '${DateTime.now().toIso8601String()} $message\n';
    debugPrint(line.trim());
    _tail = _tail
        .then((_) async {
          await _file?.writeAsString(line, mode: FileMode.append, flush: true);
        })
        .catchError((Object error) {
          debugPrint('Log write failed: $error');
        });
  }
}

import 'package:flutter_test/flutter_test.dart';
import 'package:goose_app/goose_controller.dart';

/// 只替换蓝牙命令边界；不启动真实WiFi，不写手机密码存储。
class WifiController extends GooseController {
  final commands = <String>[];
  List<String> statusReply = ['WIFI', '0', '0', '0', '0'];

  /// 返回排队/设备状态回执；command为协议文本，测试断言其编码及状态不误报成功。
  @override
  Future<List<String>> wifiRequest(String command) async {
    commands.add(command);
    return command == 'W|status' ? statusReply : ['WIFI_QUEUED'];
  }
}

/// 配网校验和UI状态边界验证；无真实平台调用。
void main() {
  test('配网仅排队，不把蓝牙回执误报为HTTPS成功；开放网络允许留空', () async {
    final c = WifiController()..connected = true;
    await c.configureWifi('家里', 'test12345');
    expect(c.commands.single, startsWith('W|join|e5aeb6e9878c|'));
    expect(c.wifiWorking, isTrue);
    expect(c.wifiState, isNot(contains('已通过')));
    await c.configureWifi('open', '');
    expect(c.commands.last, 'W|join|6f70656e|-');
    c.dispose();
  });
  test('输入按UTF8字节限制；非法内容不发蓝牙', () async {
    final c = WifiController();
    for (final name in ['', '中' * 11, 'bad\u0000ssid']) {
      await expectLater(
        c.configureWifi(name, '12345678'),
        throwsFormatException,
      );
    }
    await expectLater(c.configureWifi('ok', 'short'), throwsFormatException);
    await expectLater(c.configureWifi('ok', 'z' * 64), throwsFormatException);
    expect(c.commands, isEmpty);
    c.dispose();
  });
  test('只有设备实际HTTP通过才显示成功；WiFi断开后不能保留已通过提示', () async {
    final c = WifiController()..connected = true;
    c.statusReply = ['WIFI', '3', '1', '0', '0'];
    await c.refreshWifi();
    expect(c.wifiWorking, isTrue);
    expect(c.wifiState, contains('正在测试'));
    c.statusReply = ['WIFI', '4', '1', '200', '0'];
    await c.refreshWifi();
    expect(c.wifiState, contains('已通过'));
    c.statusReply = ['WIFI', '4', '0', '200', '0'];
    await c.refreshWifi();
    expect(c.wifiState, contains('已断开'));
    c.statusReply = ['WIFI', '5', '1', '-1', '3'];
    await c.refreshWifi();
    expect(c.wifiState, contains('未通过'));
    c.dispose();
  });
}

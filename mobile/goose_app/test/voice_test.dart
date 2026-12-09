import 'package:flutter_test/flutter_test.dart';
import 'package:goose_app/goose_controller.dart';

/// 仅替代BLE传输，检验按钮会话控制；不模拟实物声音或云端识别成功。
class VoiceTestController extends GooseController {
  final List<String> commands = [];
  List<String> reply = ['VOICE', '7', 'STARTING', '1'];
  bool fail = false;

  /// 收集命令并返回预设协议回执；fail为真时模拟断线，返回Future或抛StateError。
  @override
  Future<List<String>> voiceRequest(String command) async {
    commands.add(command);
    if (fail) throw StateError('模拟断线');
    return command == 'V|cancel' ? ['VOICE', '7', 'CANCELLED', '1'] : reply;
  }
}

/// 验证不重复开启、设备确认才显示监听，以及异常退出不会伪报持续录音。
void main() {
  test(
    'one click is one session; no duplicate start; cancel closes turn',
    () async {
      final c = VoiceTestController()..connected = true;
      await c.startVoice();
      expect(c.voiceState, 'STARTING');
      expect(c.voiceMessage, contains('准备'));
      await c.startVoice();
      expect(c.commands.where((s) => s == 'V|start').length, 1);
      c.reply = ['VOICE', '7', 'LISTENING', '1'];
      await c.refreshVoice();
      expect(c.voiceMessage, contains('我在听'));
      await c.cancelVoice();
      expect(c.voiceActive, isFalse);
      expect(c.voiceMessage, contains('收音已关闭'));
      c.dispose();
    },
  );
  test(
    'silence and lost response end; they do not automatically restart',
    () async {
      final c = VoiceTestController()..connected = true;
      await c.startVoice();
      c.reply = ['VOICE', '7', 'NO_SPEECH', '1'];
      await c.refreshVoice();
      expect(c.voiceActive, isFalse);
      expect(c.voiceMessage, contains('没听到'));
      await c.refreshVoice();
      expect(c.commands.where((s) => s == 'V|start').length, 1);
      c.reply = ['VOICE', '8', 'LISTENING', '1'];
      await c.refreshVoice();
      c.fail = true;
      await c.refreshVoice();
      expect(c.voiceState, 'TIMEOUT');
      expect(c.commands.last, 'V|cancel');
      c.dispose();
    },
  );
  test('lost start acknowledgement attempts cancellation', () async {
    final c = VoiceTestController()
      ..connected = true
      ..fail = true;
    await expectLater(c.startVoice(), throwsStateError);
    expect(c.commands, ['V|start', 'V|cancel']);
    expect(c.voiceActive, isFalse);
    c.dispose();
  });
}

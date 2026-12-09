import 'dart:async';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:goose_app/goose_controller.dart';

/// 替换平台传输，真实执行设备记忆、重连调度及前后台策略，不接触真实蓝牙。
class ReconnectController extends GooseController {
  bool access = true;
  bool fail = false;
  int attempts = 0;
  int accessChecks = 0;
  Completer<void>? pending;
  String? target;

  /// 模拟已有蓝牙权限和开关，返回是否可用，无异常。
  @override
  Future<bool> restoreBluetoothAccess() async {
    accessChecks++;
    return access;
  }

  /// 模拟连接到id；可等待或失败，用于验证不会重叠连接，失败抛StateError。
  @override
  Future<void> connectRememberedDevice(String id) async {
    attempts++;
    target = id;
    if (pending != null) await pending!.future;
    if (fail) throw StateError('Out of range');
    connected = true;
  }
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  testWidgets('first install does not access Bluetooth or ask permissions', (
    tester,
  ) async {
    SharedPreferences.setMockInitialValues({});
    final controller = ReconnectController();
    await controller.initialize();
    await tester.pump(const Duration(milliseconds: 1));
    expect(controller.accessChecks, 0);
    expect(controller.attempts, 0);
    controller.dispose();
  });

  testWidgets(
    'verified identity survives process restart and reconnects only that device',
    (tester) async {
      SharedPreferences.setMockInitialValues({});
      final original = ReconnectController();
      await original.rememberDevice('known-goose');
      original.dispose();
      final reopened = ReconnectController();
      await reopened.initialize();
      await tester.pump(const Duration(milliseconds: 1));
      expect(reopened.target, 'known-goose');
      expect(reopened.connected, isTrue);
      reopened.dispose();
    },
  );

  testWidgets('retry backs off, waits in background and resumes immediately', (
    tester,
  ) async {
    SharedPreferences.setMockInitialValues({'last-goose-id-v1': 'known-goose'});
    final controller = ReconnectController()..fail = true;
    await controller.initialize();
    await tester.pump(const Duration(milliseconds: 1));
    expect(controller.attempts, 1);
    expect(controller.error, isEmpty);
    await tester.pump(const Duration(seconds: 4));
    expect(controller.attempts, 1);
    await tester.pump(const Duration(seconds: 1));
    expect(controller.attempts, 2);
    controller.setForeground(false);
    await tester.pump(const Duration(minutes: 2));
    expect(controller.attempts, 2);
    controller.fail = false;
    controller.setForeground(true);
    await tester.pump(const Duration(milliseconds: 1));
    expect(controller.attempts, 3);
    expect(controller.connected, isTrue);
    controller.dispose();
  });

  testWidgets('unavailable Bluetooth waits; return to foreground rechecks it', (
    tester,
  ) async {
    SharedPreferences.setMockInitialValues({'last-goose-id-v1': 'known-goose'});
    final controller = ReconnectController()..access = false;
    await controller.initialize();
    await tester.pump(const Duration(milliseconds: 1));
    expect(controller.attempts, 0);
    controller.access = true;
    controller.setForeground(true);
    await tester.pump(const Duration(milliseconds: 1));
    expect(controller.connected, isTrue);
    controller.dispose();
  });

  testWidgets(
    'pending reconnect is unique and manual disconnect stays disconnected',
    (tester) async {
      SharedPreferences.setMockInitialValues({
        'last-goose-id-v1': 'known-goose',
      });
      final controller = ReconnectController()..pending = Completer<void>();
      await controller.initialize();
      await tester.pump(const Duration(milliseconds: 1));
      await controller.reconnectRemembered();
      controller.setForeground(true);
      await tester.pump(const Duration(milliseconds: 1));
      expect(controller.attempts, 1);
      controller.pending!.complete();
      await tester.pump(const Duration(milliseconds: 1));
      await controller.disconnect();
      controller.setForeground(true);
      await tester.pump(const Duration(minutes: 1));
      expect(controller.connected, isFalse);
      expect(controller.attempts, 1);
      expect(controller.rememberedDeviceId, 'known-goose');
      controller.dispose();
    },
  );
}

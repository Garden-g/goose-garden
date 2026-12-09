import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:goose_app/goose_controller.dart';
import 'package:goose_app/wifi_setup.dart';

void main() {
  final binding = TestWidgetsFlutterBinding.ensureInitialized();
  tearDown(() {
    binding.defaultBinaryMessenger.setMockMethodCallHandler(
      wifiShareChannel,
      null,
    );
  });

  testWidgets('读取分享二维码后保留中文名称，确认才交给配网流程', (tester) async {
    binding.defaultBinaryMessenger.setMockMethodCallHandler(wifiShareChannel, (
      call,
    ) async {
      if (call.method == 'pickImage') {
        return {'ssid': '家里的网络', 'password': 'example123', 'type': 'WPA'};
      }
      return null;
    });
    final controller = GooseController()..connected = true;
    final shared = ValueNotifier<WifiCredentials?>(null);
    WifiCredentials? selected;
    await tester.pumpWidget(
      MaterialApp(
        home: Builder(
          builder: (context) {
            return TextButton(
              onPressed: () async {
                selected = await showDialog<WifiCredentials>(
                  context: context,
                  builder: (_) => WifiSetupDialog(
                    controller: controller,
                    sharedNetwork: shared,
                  ),
                );
              },
              child: const Text('开始配网'),
            );
          },
        ),
      ),
    );
    await tester.tap(find.text('开始配网'));
    await tester.pumpAndSettle();
    expect(find.text('手动填写'), findsNothing);
    await tester.tap(find.text('其他配网方式'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('从相册读取二维码'));
    await tester.pumpAndSettle();
    expect(find.text('已读取 家里的网络'), findsOneWidget);
    expect(find.text('example123'), findsNothing);
    expect(selected, isNull);
    await tester.tap(find.text('连接并测试'));
    await tester.pumpAndSettle();
    expect(selected?.ssid, '家里的网络');
    expect(selected?.password, 'example123');
    controller.dispose();
    shared.dispose();
  });

  testWidgets('手填名称使用普通文本和系统输入建议，可输入中文', (tester) async {
    binding.defaultBinaryMessenger.setMockMethodCallHandler(wifiShareChannel, (
      call,
    ) async {
      return call.method == 'networkName' ? '当前中文网络' : null;
    });
    final controller = GooseController()..connected = true;
    final shared = ValueNotifier<WifiCredentials?>(null);
    await tester.pumpWidget(
      MaterialApp(
        home: Scaffold(
          body: WifiSetupDialog(controller: controller, sharedNetwork: shared),
        ),
      ),
    );
    await tester.tap(find.text('其他配网方式'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('手动填写'));
    await tester.pumpAndSettle();
    final networkField = find.byType(EditableText).first;
    final widget = tester.widget<EditableText>(networkField);
    expect(widget.keyboardType, TextInputType.text);
    expect(widget.enableSuggestions, isTrue);
    expect(widget.controller.text, '当前中文网络');
    await tester.enterText(networkField, '另一处中文网络');
    expect(widget.controller.text, '另一处中文网络');
    await tester.pumpWidget(const SizedBox());
    controller.dispose();
    shared.dispose();
  });
}

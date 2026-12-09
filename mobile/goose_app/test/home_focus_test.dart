import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:goose_app/main.dart';
import 'package:goose_app/goose_controller.dart';

/// UI测试替身：只记录用户意图，设备计时与BLE由独立实机测试验证。
class FocusUiController extends GooseController {
  final operations = <String>[];
  @override
  Future<void> initialize() async {
    ready = true;
    connected = true;
    focusAvailable = true;
    notifyListeners();
  }

  @override
  Future<void> focusCommand(String operation, {int? minutes}) async {
    operations.add(operation);
    if (operation == 'press') focusPhase = focusPhase == 0 ? 1 : 2;
    if (operation == 'reset') {
      focusPhase = 0;
      focusSeconds = focusMinutes * 60;
    }
    if (operation == 'set') {
      focusMinutes = minutes!;
      focusSeconds = minutes * 60;
    }
    notifyListeners();
  }
}

/// 确认已批准的精简首页和按钮都接到控制器，没有再混入护肤或Codex卡片。
void main() {
  testWidgets(
    'compact home contains real focus controls and no skincare or Codex',
    (tester) async {
      tester.view.physicalSize = const Size(384, 792);
      tester.view.devicePixelRatio = 1;
      addTearDown(tester.view.resetPhysicalSize);
      addTearDown(tester.view.resetDevicePixelRatio);
      final controller = FocusUiController();
      await tester.pumpWidget(
        MaterialApp(home: GardenHome(controller: controller)),
      );
      await tester.pump(const Duration(milliseconds: 400));
      expect(find.text('专注一会儿'), findsOneWidget);
      expect(find.text('25:00'), findsOneWidget);
      expect(find.text('今晚护肤'), findsNothing);
      expect(find.text('Codex'), findsNothing);
      expect(find.text('有话跟鹅说'), findsNothing);
      expect(find.byTooltip('跟它说话'), findsOneWidget);
      await tester.tap(find.text('30 分'));
      await tester.pump();
      expect(find.text('30:00'), findsOneWidget);
      await tester.tap(find.text('开始专注'));
      await tester.pump();
      expect(controller.operations, contains('press'));
      expect(find.text('暂停'), findsOneWidget);
      await tester.tap(find.text('重置'));
      await tester.pump();
      expect(controller.operations.last, 'reset');
      await tester.pumpWidget(const SizedBox());
      await tester.pump(const Duration(seconds: 1));
    },
  );
}

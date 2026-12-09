import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:goose_app/main.dart';
import 'package:goose_app/goose_controller.dart';

/// 无平台调用的UI测试控制器；仅替代手机存储，不模拟成功蓝牙连接。
class LocalTestController extends GooseController {
  int saves = 0;
  @override
  Future<void> initialize() async {
    ready = true;
    notifyListeners();
  }

  @override
  Future<void> saveLocal() async {
    saves++;
    notifyListeners();
  }
}

void main() {
  testWidgets(
    'offline editor persists draft; sync and pet actions require real connection',
    (tester) async {
      tester.view.physicalSize = const Size(430, 1000);
      tester.view.devicePixelRatio = 1;
      addTearDown(tester.view.resetPhysicalSize);
      addTearDown(tester.view.resetDevicePixelRatio);
      final controller = LocalTestController();
      await tester.pumpWidget(
        MaterialApp(
          theme: ThemeData(useMaterial3: true, scaffoldBackgroundColor: paper),
          home: GardenHome(controller: controller),
        ),
      );
      await tester.pump(const Duration(milliseconds: 400));
      expect(find.text('未连接'), findsWidgets);
      await tester.tap(find.text('安排').last);
      await tester.pump();
      await tester.tap(find.text('护肤').last);
      await tester.pump();
      final sync = tester.widget<FilledButton>(
        find.widgetWithText(FilledButton, '同步这一周到大鹅'),
      );
      expect(sync.onPressed, isNull);
      await tester.tap(find.text('添加一步'));
      await tester.pump(const Duration(milliseconds: 300));
      await tester.enterText(find.byType(TextField), '保湿霜');
      await tester.tap(find.text('保存'));
      await tester.pump(const Duration(milliseconds: 400));
      expect(controller.saves, 1);
      expect(find.text('保湿霜'), findsOneWidget);
      await tester.tap(find.text('逗鹅').last);
      await tester.pump();
      expect(
        tester
            .widget<OutlinedButton>(find.widgetWithText(OutlinedButton, '拍翅膀'))
            .onPressed,
        isNull,
      );
      await tester.pump(const Duration(seconds: 2));
      await tester.pumpWidget(const SizedBox());
      await tester.pump(const Duration(seconds: 1));
    },
  );
}

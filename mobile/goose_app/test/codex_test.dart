import 'dart:convert';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:goose_app/goose_controller.dart';
import 'package:goose_app/main.dart';
import 'package:goose_app/plan.dart';

/// 替代BLE线路；走真实分页/分片解析，不连接设备或改Codex。
class CodexTestController extends GooseController {
  final rows = <Map<String, dynamic>>[
    {
      'id': '11111111-1111-4111-8111-111111111111',
      'title': '界面改动',
      'project': 'hardware',
      'state': 'followup',
      'ignored': false,
    },
    {
      'id': '22222222-2222-4222-8222-222222222222',
      'title': '另一件事',
      'project': '小院',
      'state': 'running',
      'ignored': false,
    },
  ];
  final commands = <String>[];
  List<int> response = [];
  bool fail = false, badOffset = false;

  /// 仅设置就绪，不申请权限或启动真实连接。
  @override
  Future<void> initialize() async {
    ready = true;
    connected = true;
    notifyListeners();
  }

  /// 生成Mac确认和结果分片；失败保持模拟Mac原条目。
  @override
  Future<List<String>> codexRequest(String command) async {
    commands.add(command);
    final parts = command.split('|');
    if (parts[1] == 'poll') {
      final offset = int.parse(parts[3]),
          end = (offset + 48).clamp(0, response.length);
      return [
        'CODEX_DATA',
        '${response.length}',
        '${offset + (badOffset ? 1 : 0)}',
        hexEncode(response.sublist(offset, end)),
      ];
    }
    Map<String, dynamic> result;
    if (fail) {
      result = {'ok': false, 'error': 'Macbook暂未完成'};
    } else if (parts[1] == 'list') {
      final offset = int.parse(parts[2]);
      result = {
        'ok': true,
        'total': rows.length,
        'offset': offset,
        'items': rows.skip(offset).take(4).toList(),
      };
    } else {
      rows.removeWhere((row) => row['id'] == parts[2]);
      result = {'ok': true, 'action': 'ignore'};
    }
    response = utf8.encode(jsonEncode(result));
    return ['CODEX_JOB', '1'];
  }
}

void main() {
  test('dismiss only after Mac and device confirmation', () async {
    final c = CodexTestController()..connected = true;
    await c.refreshCodex();
    expect(c.codexItems.length, 2);
    c.fail = true;
    await expectLater(c.dismissCodex(c.codexItems.first), throwsStateError);
    expect(c.codexItems.length, 2);
    c.fail = false;
    await c.dismissCodex(c.codexItems.first);
    expect(c.codexItems.single.title, '另一件事');
    await c.refreshCodex();
    expect(c.codexItems.length, 1);
    c.dispose();
  });
  test(
    'all three active states reject before sending BLE and stale local reference is blocked',
    () async {
      final c = CodexTestController()..connected = true;
      await c.refreshCodex();
      final allowed = c.codexItems.first;
      for (final state in ['running', 'waiting', 'review']) {
        final locked = CodexEntry(
          id: allowed.id,
          title: allowed.title,
          project: allowed.project,
          state: state,
          ignored: false,
        );
        final before = c.commands.length;
        expect(locked.canDismiss, isFalse);
        await expectLater(c.dismissCodex(locked), throwsStateError);
        c.codexItems = [locked];
        await expectLater(c.dismissCodex(allowed), throwsStateError);
        expect(c.commands.length, before);
      }
      expect(allowed.canDismiss, isTrue);
      c.dispose();
    },
  );
  test('bad offset retains verified catalog', () async {
    final c = CodexTestController()..connected = true;
    await c.refreshCodex();
    c.badOffset = true;
    await expectLater(c.refreshCodex(), throwsStateError);
    expect(c.codexItems.length, 2);
    c.dispose();
  });
  testWidgets('arrange Codex dismissal has no ignored history or archive UI', (
    tester,
  ) async {
    tester.view.physicalSize = const Size(384, 792);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);
    final c = CodexTestController();
    await tester.pumpWidget(MaterialApp(home: GardenHome(controller: c)));
    await tester.pump(const Duration(milliseconds: 400));
    await tester.tap(find.text('安排').last);
    await tester.pumpAndSettle();
    expect(find.text('Codex'), findsOneWidget);
    expect(find.text('界面改动'), findsOneWidget);
    final buttons = tester
        .widgetList<OutlinedButton>(find.widgetWithText(OutlinedButton, '不再提醒'))
        .toList();
    expect(buttons[0].onPressed, isNotNull);
    expect(buttons[1].onPressed, isNull);
    await tester.tap(find.text('不再提醒').first);
    await tester.pumpAndSettle();
    expect(find.text('界面改动'), findsNothing);
    expect(find.text('另一件事'), findsOneWidget);
    expect(find.textContaining('已忽略'), findsNothing);
    expect(tester.takeException(), isNull);
    await tester.pumpWidget(const SizedBox());
    await tester.pump(const Duration(seconds: 1));
  });
}

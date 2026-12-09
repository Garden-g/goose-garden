import 'dart:async';
import 'package:flutter_test/flutter_test.dart';
import 'package:flutter/material.dart';
import 'package:goose_app/main.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:goose_app/goose_controller.dart';
import 'package:goose_app/plan.dart';
import 'package:goose_app/todo.dart';

/// 模拟设备原子提交与回读；只在内存处理O协议，不访问蓝牙或Mac。
class TodoController extends GooseController {
  /// widget测试只就绪，不触发真实平台蓝牙。
  @override
  Future<void> initialize() async {
    ready = true;
    connected = true;
    notifyListeners();
  }

  /// 安排页默认Codex测试不访问Mac或设备。
  @override
  Future<void> refreshCodex() async {
    codexLoaded = true;
    notifyListeners();
  }

  List<int> saved = [1, 0], pending = [];
  final commands = <String>[];
  bool badRead = false, failCommit = false;
  Completer<void>? pauseMeta;

  /// 返回与固件一致的O协议；坏回读/存储错误由测试显式注入。
  @override
  Future<List<String>> todoRequest(String command) async {
    commands.add(command);
    final p = command.split('|');
    switch (p[1]) {
      case 'meta':
        if (pauseMeta != null) {
          final wait = pauseMeta!;
          pauseMeta = null;
          await wait.future;
        }
        return [
          'TODO',
          '1',
          '${saved.length}',
          '${planHash(saved)}',
          '${saved[1]}',
        ];
      case 'begin':
        pending = [];
        return ['TODO_BEGIN'];
      case 'data':
        expect(int.parse(p[2]), pending.length);
        pending.addAll(hexDecode(p[3]));
        return ['TODO_DATA', '${pending.length}'];
      case 'commit':
        if (failCommit) throw StateError('storage');
        saved = List.of(pending);
        return ['TODO_SAVED', '${planHash(saved)}'];
      case 'read':
        final at = int.parse(p[2]), end = (at + 80).clamp(0, saved.length);
        final block = saved.sublist(at, end);
        if (badRead) block[0] ^= 1;
        return ['TODO_BYTES', '$at', hexEncode(block)];
      default:
        throw StateError(command);
    }
  }
}

/// 生成完整本地条目；id/text/done均为纯测试数据。
Map<String, dynamic> row(String id, String text, [bool done = false]) => {
  'id': id,
  'text': text,
  'done': done,
};

void main() {
  testWidgets(
    'todo editor changes name and checkbox keeps completed row on phone',
    (tester) async {
      SharedPreferences.setMockInitialValues({});
      tester.view.physicalSize = const Size(384, 792);
      tester.view.devicePixelRatio = 1;
      addTearDown(tester.view.resetPhysicalSize);
      addTearDown(tester.view.resetDevicePixelRatio);
      final c = TodoController()..todos = [row('1', '原名称')];
      await tester.pumpWidget(MaterialApp(home: GardenHome(controller: c)));
      await tester.pump(const Duration(milliseconds: 400));
      await tester.tap(find.text('安排').last);
      await tester.pumpAndSettle();
      await tester.tap(find.text('待办'));
      await tester.pumpAndSettle();
      await tester.tap(find.byTooltip('修改待办'));
      await tester.pumpAndSettle();
      await tester.enterText(find.byType(TextFormField), '新名称');
      await tester.tap(find.text('保存'));
      await tester.pumpAndSettle();
      expect(c.todos.single['text'], '新名称');
      expect(c.saved, encodeTodos(c.todos));
      await tester.tap(find.byType(Checkbox));
      await tester.pumpAndSettle();
      expect(c.todos.single['done'], true);
      expect(c.saved, [1, 0]);
      expect(find.text('新名称'), findsOneWidget);
      expect(tester.takeException(), isNull);
      await tester.pumpWidget(const SizedBox());
      await tester.pump(const Duration(seconds: 1));
    },
  );

  setUp(() => SharedPreferences.setMockInitialValues({}));
  test('encode pending only, strict Unicode and clear-empty frame', () {
    expect(encodeTodos([]), [1, 0]);
    expect(encodeTodos([row('1', '完成', true)]), [1, 0]);
    expect(encodeTodos([row('1', '买菜'), row('2', '完成', true)])[1], 1);
    expect(() => encodeTodos([row('1', 'a\nb')]), throwsFormatException);
    expect(() => encodeTodos([row('1', '鹅' * 81)]), throwsFormatException);
    expect(
      () => encodeTodos([row('1', 'a'), row('1', 'b')]),
      throwsFormatException,
    );
  });
  test(
    'offline edits persist to phone, next connection verifies board',
    () async {
      final c = TodoController();
      await c.saveTodos([row('1', '买菜')]);
      expect(c.todoDirty, true);
      expect(c.commands, isEmpty);
      expect(
        (await SharedPreferences.getInstance()).getString('todos-v1'),
        contains('买菜'),
      );
      c.connected = true;
      await c.syncTodos();
      expect(c.saved, encodeTodos(c.todos));
      expect(c.todoDirty, false);
      expect(c.todoState, contains('已同步'));
      c.dispose();
    },
  );
  test(
    'add rename complete undo delete all synchronize full snapshot',
    () async {
      final c = TodoController()..connected = true;
      await c.saveTodos([row('1', 'A')]);
      expect(c.saved, encodeTodos(c.todos));
      await c.saveTodos([row('1', '改成中文')]);
      expect(c.saved, encodeTodos(c.todos));
      await c.saveTodos([row('1', '改成中文', true)]);
      expect(c.saved, [1, 0]);
      expect(c.todos.single['done'], true);
      await c.saveTodos([row('1', '改成中文')]);
      expect(c.saved[1], 1);
      await c.saveTodos([]);
      expect(c.saved, [1, 0]);
      c.dispose();
    },
  );
  test(
    'bad read or failed commit never reports synced, phone draft retained',
    () async {
      final c = TodoController()
        ..connected = true
        ..failCommit = true;
      await c.saveTodos([row('1', '别丢')]);
      expect(c.todoDirty, true);
      expect(c.todos.length, 1);
      expect(c.saved, [1, 0]);
      expect(c.todoState, isNot(contains('已同步')));
      c.failCommit = false;
      c.badRead = true;
      await expectLater(c.syncTodos(), throwsStateError);
      expect(c.todoDirty, true);
      c.badRead = false;
      await c.syncTodos();
      expect(c.todoDirty, false);
      c.dispose();
    },
  );
  test(
    'concurrent modification catches up without a second transfer racing',
    () async {
      final c = TodoController()..connected = true;
      c.todos = [row('1', '旧')];
      final gate = Completer<void>();
      c.pauseMeta = gate;
      final first = c.syncTodos();
      final edit = c.saveTodos([row('1', '新')]);
      await Future<void>.delayed(const Duration(milliseconds: 10));
      gate.complete();
      await Future.wait([first, edit]);
      expect(c.saved, encodeTodos([row('1', '新')]));
      expect(c.todoDirty, false);
      c.dispose();
    },
  );
}

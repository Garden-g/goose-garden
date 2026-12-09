import 'dart:async';
import 'dart:math' as math;
import 'dart:ui' as ui;
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'app_log.dart';
import 'goose_controller.dart';
import 'plan.dart';
import 'wifi_setup.dart';

const paper = Color(0xfff8f5e9),
    ink = Color(0xff283d30),
    green = Color(0xff335b3d),
    meadow = Color(0xffe8edda);

/// 初始化日志并启动手机App；日志文件不可写不阻止打开界面，错误仍输出调试控制台。
Future<void> main() async {
  WidgetsFlutterBinding.ensureInitialized();
  try {
    await AppLog.initialize();
  } catch (e) {
    debugPrint('Log initialization failed: $e');
  }
  runApp(const GooseApp());
}

/// App 主题与入口，无后台服务器，颜色沿用已确认设计。
class GooseApp extends StatelessWidget {
  /// 创建根组件；key 用于 Flutter 元素识别，无异常。
  const GooseApp({super.key});

  /// 返回 Material 界面；context 为 Flutter 上下文，无副作用。
  @override
  Widget build(BuildContext context) => MaterialApp(
    title: '大鹅的小院',
    debugShowCheckedModeBanner: false,
    theme: ThemeData(
      useMaterial3: true,
      scaffoldBackgroundColor: paper,
      colorScheme: ColorScheme.fromSeed(seedColor: green, surface: paper),
      appBarTheme: const AppBarTheme(
        backgroundColor: paper,
        foregroundColor: ink,
      ),
      filledButtonTheme: FilledButtonThemeData(
        style: FilledButton.styleFrom(
          backgroundColor: green,
          foregroundColor: paper,
          minimumSize: const Size.fromHeight(50),
          shape: RoundedRectangleBorder(
            borderRadius: BorderRadius.circular(13),
          ),
        ),
      ),
    ),
    home: const GardenHome(),
  );
}

/// 三页主界面；控制器负责真实 BLE，界面仅处理用户输入和反馈。
class GardenHome extends StatefulWidget {
  final GooseController? controller;

  /// 创建主界面；无 I/O，无异常。
  const GardenHome({super.key, this.controller});
  @override
  State<GardenHome> createState() => _GardenHomeState();
}

class _GardenHomeState extends State<GardenHome> with WidgetsBindingObserver {
  late final GooseController controller;
  int page = 0,
      day = DateTime.now().toUtc().add(const Duration(hours: 8)).weekday - 1;
  String action = 'walk';
  int arrangeTab = 0;
  final todoField = TextEditingController();
  final sharedNetwork = ValueNotifier<WifiCredentials?>(null);
  bool wifiDialogOpen = false;
  Timer? minuteTimer;

  /// 启动本地加载与分钟刷新；控制器异常由自身显示，不在启动时申请权限。
  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    controller = widget.controller ?? GooseController();
    controller.addListener(_updated);
    unawaited(controller.initialize());
    if (supportsWifiShare) {
      wifiShareChannel.setMethodCallHandler((call) async {
        if (call.method == 'imageShared') await readSharedWifi();
      });
      WidgetsBinding.instance.addPostFrameCallback(
        (_) => unawaited(readSharedWifi()),
      );
    }
    minuteTimer = Timer.periodic(const Duration(minutes: 1), (_) {
      if (mounted) {
        setState(() {});
      }
    });
  }

  /// 收到业务状态后重绘，销毁期间忽略，无异常。
  void _updated() {
    if (mounted) {
      setState(() {});
    }
  }

  /// 清理定时器与蓝牙订阅，防止页面退出后继续更新，无异常。
  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    minuteTimer?.cancel();
    todoField.dispose();
    if (supportsWifiShare) wifiShareChannel.setMethodCallHandler(null);
    sharedNetwork.dispose();
    controller.removeListener(_updated);
    controller.dispose();
    super.dispose();
  }

  /// App退后台时撤销本次收音；异常只记日志，设备断连/超时也会独立结束，无返回值。
  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state == AppLifecycleState.resumed) {
      controller.setForeground(true);
    } else if (state == AppLifecycleState.paused ||
        state == AppLifecycleState.detached) {
      controller.setForeground(false);
    }
    if (state == AppLifecycleState.paused ||
        state == AppLifecycleState.detached) {
      unawaited(
        controller.cancelVoice().catchError((Object _) {
          AppLog.write('VOICE_BACKGROUND_CANCEL_PENDING');
        }),
      );
    }
  }

  /// 单次说话入口；按钮按真实设备状态变化，不申请手机麦克风权限，输入来自桌上的大鹅。
  Widget voiceButton() => IconButton.filled(
    tooltip: controller.voiceActive ? '结束这次对话' : '跟它说话',
    onPressed: !controller.connected || controller.busy
        ? null
        : () => perform(
            controller.voiceActive
                ? controller.cancelVoice
                : controller.startVoice,
          ),
    style: IconButton.styleFrom(
      backgroundColor: green,
      foregroundColor: paper,
      fixedSize: const Size(48, 48),
    ),
    icon: Icon(
      controller.voiceActive
          ? Icons.stop_circle_outlined
          : Icons.mic_none_outlined,
      size: 25,
    ),
  );

  /// 显示简短反馈；message 为中文提示，组件销毁后忽略。
  void message(String message) {
    if (!mounted) {
      return;
    }
    ScaffoldMessenger.of(
      context,
    ).showSnackBar(SnackBar(content: Text(message)));
  }

  /// 操作失败展示控制器错误，成功展示用户可读回执；不吞掉设备业务错误。
  Future<void> perform(
    Future<void> Function() operation, [
    String? success,
  ]) async {
    final okay = await controller.run(operation);
    if (!okay && controller.error.isNotEmpty) {
      message(controller.error);
    } else if (okay && success != null) {
      message(success);
    }
  }

  /// 显示实际扫描结果让用户选择，避免自动连到附近另一只大鹅；扫描/连接失败由 perform 处理。
  Future<void> findGoose() async {
    await perform(controller.scan);
    if (!mounted || controller.devices.isEmpty) {
      return;
    }
    final selected = await showModalBottomSheet<int>(
      context: context,
      showDragHandle: true,
      builder: (context) => SafeArea(
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            const Padding(
              padding: EdgeInsets.all(16),
              child: Text('选择你的大鹅', style: TextStyle(fontSize: 20)),
            ),
            ...controller.devices.asMap().entries.map(
              (entry) => ListTile(
                leading: const Icon(Icons.pets_outlined),
                title: const Text('GooseGarden'),
                subtitle: Text(entry.value.device.remoteId.str),
                trailing: Text('${entry.value.rssi} dBm'),
                onTap: () => Navigator.pop(context, entry.key),
              ),
            ),
            const SizedBox(height: 16),
          ],
        ),
      ),
    );
    if (selected != null) {
      await perform(
        () => controller.connect(controller.devices[selected].device),
        '已连接大鹅，时间已校准',
      );
    }
  }

  /// 编辑或新增一个名称，确认后验证并保存到手机；取消不更改计划，输入错误留在弹窗。
  Future<void> editName(int? index) async {
    if (controller.busy) {
      return;
    }
    if (index == null && controller.plan[day].length >= 6) {
      message('每晚最多安排 6 步');
      return;
    }
    final input = TextEditingController(
      text: index == null ? '' : controller.plan[day][index],
    );
    String? inputError;
    final name = await showDialog<String>(
      context: context,
      builder: (context) => StatefulBuilder(
        builder: (context, update) => AlertDialog(
          title: Text(index == null ? '添加一步' : '修改护肤品'),
          content: TextField(
            controller: input,
            autofocus: true,
            maxLength: 16,
            decoration: InputDecoration(
              labelText: '护肤品名称',
              helperText: '可留空整天计划，表示今晚不安排',
              errorText: inputError,
            ),
          ),
          actions: [
            TextButton(
              onPressed: () => Navigator.pop(context),
              child: const Text('取消'),
            ),
            FilledButton(
              onPressed: () {
                try {
                  validateName(input.text.trim());
                  Navigator.pop(context, input.text.trim());
                } catch (e) {
                  update(() => inputError = '请输入 1–16 个字符的名称');
                }
              },
              child: const Text('保存'),
            ),
          ],
        ),
      ),
    );
    // 让弹窗退场动画完成后再释放输入控制器，避免动画帧访问已销毁对象。
    Future<void>.delayed(const Duration(seconds: 1), input.dispose);
    if (name == null || !mounted) {
      return;
    }
    setState(() {
      if (index == null) {
        controller.plan[day].add(name);
      } else {
        controller.plan[day][index] = name;
      }
    });
    try {
      await controller.saveLocal();
    } catch (_) {
      message('手机保存失败，请重试');
    }
  }

  /// 调整步骤或删除，更新本地草稿但不自动覆盖设备；delta 为空表示删除。
  Future<void> move(int index, int? delta) async {
    if (controller.busy) {
      return;
    }
    setState(() {
      final items = controller.plan[day];
      if (delta == null) {
        items.removeAt(index);
      } else {
        final other = index + delta;
        final value = items[index];
        items[index] = items[other];
        items[other] = value;
      }
    });
    try {
      await controller.saveLocal();
    } catch (_) {
      message('手机保存失败，请重试');
    }
  }

  /// 构建固定标题，状态来自真实连接，不在未连接时展示虚构电量。
  Widget heading(String eyebrow, String title, {bool compact = false}) =>
      Padding(
        padding: EdgeInsets.only(
          top: compact ? 4 : 8,
          bottom: compact ? 16 : 20,
        ),
        child: Row(
          children: [
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(
                    eyebrow,
                    style: TextStyle(
                      fontSize: compact ? 10 : 12,
                      color: const Color(0xff65715e),
                    ),
                  ),
                  SizedBox(height: compact ? 4 : 7),
                  Text(
                    title,
                    style: TextStyle(
                      fontSize: compact ? 22 : 29,
                      fontWeight: FontWeight.w600,
                      color: ink,
                    ),
                  ),
                ],
              ),
            ),
            if (!compact)
              Chip(
                label: Text(
                  controller.connected ? '已连接' : '未连接',
                  style: const TextStyle(fontSize: 11),
                ),
                visualDensity: VisualDensity.compact,
                backgroundColor: meadow,
                side: BorderSide.none,
              ),
          ],
        ),
      );

  /// 专注卡片使用设备秒数；所有按钮经BLE回执才改变界面，断线时禁用控制，保留上次快照。
  Widget focusCard() => Container(
    margin: const EdgeInsets.only(top: 20),
    padding: const EdgeInsets.all(16),
    decoration: BoxDecoration(
      border: Border.all(color: const Color(0xffd6dacb)),
      borderRadius: BorderRadius.circular(18),
    ),
    child: Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Row(
          children: [
            const Expanded(
              child: Text(
                '专注一会儿',
                style: TextStyle(fontSize: 16, fontWeight: FontWeight.w600),
              ),
            ),
            for (final minutes in [25, 30])
              Padding(
                padding: const EdgeInsets.only(left: 4),
                child: ChoiceChip(
                  label: Text(
                    '$minutes 分',
                    style: const TextStyle(fontSize: 12),
                  ),
                  selected: controller.focusMinutes == minutes,
                  showCheckmark: false,
                  visualDensity: VisualDensity.compact,
                  padding: const EdgeInsets.symmetric(horizontal: 2),
                  side: BorderSide.none,
                  selectedColor: meadow,
                  shape: const StadiumBorder(),
                  onSelected:
                      controller.connected &&
                          controller.focusAvailable &&
                          !controller.busy &&
                          controller.focusPhase == 0
                      ? (_) => perform(
                          () =>
                              controller.focusCommand('set', minutes: minutes),
                        )
                      : null,
                ),
              ),
          ],
        ),
        const SizedBox(height: 12),
        Row(
          mainAxisAlignment: MainAxisAlignment.spaceBetween,
          children: [
            Text(
              controller.focusClock,
              style: const TextStyle(
                fontSize: 38,
                fontWeight: FontWeight.w600,
                fontFeatures: [ui.FontFeature.tabularFigures()],
              ),
            ),
            FilledButton(
              onPressed:
                  controller.connected &&
                      controller.focusAvailable &&
                      !controller.busy
                  ? () => perform(() => controller.focusCommand('press'))
                  : null,
              style: FilledButton.styleFrom(
                minimumSize: const Size(0, 42),
                padding: const EdgeInsets.symmetric(horizontal: 14),
              ),
              child: Text(
                controller.focusActionLabel,
                style: const TextStyle(fontSize: 13),
              ),
            ),
          ],
        ),
        const SizedBox(height: 8),
        Row(
          children: [
            Expanded(
              child: Text(
                controller.focusNote,
                style: const TextStyle(
                  fontSize: 11,
                  height: 1.5,
                  color: Color(0xff65715e),
                ),
              ),
            ),
            TextButton(
              onPressed:
                  controller.connected &&
                      controller.focusAvailable &&
                      !controller.busy
                  ? () => perform(() => controller.focusCommand('reset'))
                  : null,
              style: TextButton.styleFrom(
                minimumSize: const Size(40, 36),
                padding: const EdgeInsets.only(left: 8),
              ),
              child: const Text('重置', style: TextStyle(fontSize: 12)),
            ),
          ],
        ),
      ],
    ),
  );

  /// 已批准的精简首页：小院、真实日期电量、小连接/麦克风按钮和设备番茄钟；护肤只放计划页。
  Widget home() {
    final now = DateTime.now().toUtc().add(const Duration(hours: 8));
    final today = now.weekday - 1;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        heading('把日子慢慢过，嘎。', '大鹅的小院', compact: true),
        const GooseGarden(action: 'walk'),
        const SizedBox(height: 12),
        Row(
          mainAxisAlignment: MainAxisAlignment.spaceBetween,
          children: [
            Text(
              '${now.month} 月 ${now.day} 日 · 星期${weekNames[today].substring(1)}',
              style: const TextStyle(fontSize: 11),
            ),
            Text(
              controller.battery == null || !controller.connected
                  ? '中国时间 UTC+8'
                  : '设备电量约 ${controller.battery}%',
              style: const TextStyle(fontSize: 11),
            ),
          ],
        ),
        const SizedBox(height: 20),
        Row(
          mainAxisAlignment: MainAxisAlignment.spaceBetween,
          children: [
            OutlinedButton.icon(
              onPressed: controller.busy || !controller.ready
                  ? null
                  : controller.connected
                  ? () => perform(controller.disconnect)
                  : findGoose,
              style: OutlinedButton.styleFrom(
                minimumSize: const Size(0, 36),
                padding: const EdgeInsets.symmetric(horizontal: 12),
                side: const BorderSide(color: Color(0xffbdc9b4)),
              ),
              icon: Icon(
                Icons.circle,
                size: 6,
                color: controller.connected
                    ? const Color(0xff69875d)
                    : const Color(0xff859178),
              ),
              label: Text(
                controller.connected ? '已连接' : '未连接',
                style: const TextStyle(fontSize: 12),
              ),
            ),
            voiceButton(),
          ],
        ),
        focusCard(),
      ],
    );
  }

  /// 安排统一入口；保留护肤编辑，Codex与待办均使用真实蓝牙，待办手机保存后自动同步。
  Widget arrangements() => Column(
    crossAxisAlignment: CrossAxisAlignment.start,
    children: [
      heading('要做的事，慢慢安排。', '安排'),
      const SizedBox(height: 6),
      Container(
        padding: const EdgeInsets.all(4),
        decoration: BoxDecoration(
          color: meadow,
          borderRadius: BorderRadius.circular(14),
        ),
        child: Row(
          children: List.generate(
            3,
            (index) => Expanded(
              child: TextButton(
                style: TextButton.styleFrom(
                  backgroundColor: arrangeTab == index
                      ? paper
                      : Colors.transparent,
                  foregroundColor: ink,
                  minimumSize: const Size(0, 44),
                  shape: RoundedRectangleBorder(
                    borderRadius: BorderRadius.circular(10),
                  ),
                ),
                onPressed: () {
                  setState(() => arrangeTab = index);
                  if (index == 0 && controller.connected && !controller.busy) {
                    unawaited(perform(controller.refreshCodex));
                  }
                },
                child: Text(['Codex', '护肤', '待办'][index]),
              ),
            ),
          ),
        ),
      ),
      const SizedBox(height: 24),
      if (arrangeTab == 0)
        codexPanel()
      else if (arrangeTab == 1)
        planner()
      else
        todoPanel(),
    ],
  );

  /// 一行Codex元数据与不再提醒按钮；entry来自校验过的Mac目录，不在手机直接改Codex。
  Widget codexRow(CodexEntry entry) => Container(
    padding: const EdgeInsets.symmetric(vertical: 16),
    decoration: const BoxDecoration(
      border: Border(bottom: BorderSide(color: Color(0xffdcdcc9))),
    ),
    child: Row(
      children: [
        Expanded(
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Text(
                entry.title,
                style: TextStyle(
                  fontSize: 14,
                  height: 1.5,
                  color: entry.ignored ? const Color(0xff65715e) : ink,
                ),
              ),
              const SizedBox(height: 6),
              Wrap(
                spacing: 10,
                runSpacing: 4,
                children: [
                  Text(
                    entry.project,
                    style: const TextStyle(
                      fontSize: 11,
                      color: Color(0xff65715e),
                    ),
                  ),
                  Text(
                    entry.label,
                    style: const TextStyle(fontSize: 11, color: green),
                  ),
                ],
              ),
            ],
          ),
        ),
        const SizedBox(width: 10),
        OutlinedButton(
          style: OutlinedButton.styleFrom(
            minimumSize: const Size(54, 38),
            padding: const EdgeInsets.symmetric(horizontal: 10),
          ),
          onPressed:
              !controller.connected || controller.busy || !entry.canDismiss
              ? null
              : () =>
                    perform(() => controller.dismissCodex(entry), '大鹅不再提醒这个对话'),
          child: Text('不再提醒', style: const TextStyle(fontSize: 12)),
        ),
      ],
    ),
  );

  /// 显示真实Codex目录；离线明确提示，刷新与操作共用控制器忙碌状态。
  Widget codexPanel() {
    final visible = controller.codexItems;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Row(
          mainAxisAlignment: MainAxisAlignment.spaceBetween,
          children: [
            const Text(
              '鹅在惦记的事',
              style: TextStyle(fontSize: 17, fontWeight: FontWeight.w600),
            ),
            IconButton(
              tooltip: '刷新Codex',
              onPressed: controller.connected && !controller.busy
                  ? () => perform(controller.refreshCodex)
                  : null,
              icon: const Icon(Icons.refresh, size: 20),
            ),
          ],
        ),
        const Text(
          '只有待跟进、已过30分钟的对话可以撤下。',
          style: TextStyle(fontSize: 12, color: Color(0xff65715e)),
        ),
        const SizedBox(height: 8),
        Text(
          !controller.connected
              ? '连接大鹅后查看 Codex'
              : controller.busy
              ? '正在刷新 Codex…'
              : '${visible.length} 项 Codex',
          style: const TextStyle(fontSize: 11, color: Color(0xff65715e)),
        ),
        if (!controller.codexLoaded)
          const Padding(
            padding: EdgeInsets.symmetric(vertical: 24),
            child: Text('点右上角刷新，查看 Codex 状态。', style: TextStyle(fontSize: 13)),
          )
        else if (visible.isEmpty)
          const Padding(
            padding: EdgeInsets.symmetric(vertical: 24),
            child: Text('暂时没有要鹅惦记的事，歇一会儿。'),
          ),
        ...visible.map(codexRow),
        const SizedBox(height: 16),
        const SizedBox(height: 14),
        const Text(
          '不再提醒，不会归档或删除Codex对话。\n发新消息重新执行时自动恢复；只打开看看不会恢复。',
          style: TextStyle(fontSize: 11, height: 1.8, color: Color(0xff65715e)),
        ),
      ],
    );
  }

  /// 添加待办；先保存手机，联网蓝牙时自动同步，失败保留待同步状态。
  Future<void> addTodo() async {
    final text = todoField.text.trim();
    if (text.isEmpty) return;
    await perform(() async {
      await controller.saveTodos([
        ...controller.todos,
        {
          'id': DateTime.now().microsecondsSinceEpoch.toString(),
          'text': text,
          'done': false,
        },
      ]);
      todoField.clear();
    });
  }

  /// 修改现有待办；保留原id/完成状态，保存到手机后自动蓝牙同步，异常由perform呈现。
  Future<void> editTodo(Map<String, dynamic> item) async {
    var draft = item['text'] as String;
    final value = await showDialog<String>(
      context: context,
      builder: (dialogContext) => AlertDialog(
        title: const Text('修改待办'),
        content: TextFormField(
          initialValue: draft,
          onChanged: (value) => draft = value,
          autofocus: true,
          maxLength: 80,
          decoration: const InputDecoration(hintText: '记件小事'),
          onFieldSubmitted: (value) => Navigator.pop(dialogContext, value),
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(dialogContext),
            child: const Text('取消'),
          ),
          TextButton(
            onPressed: () => Navigator.pop(dialogContext, draft),
            child: const Text('保存'),
          ),
        ],
      ),
    );
    if (value == null || !mounted || value.trim().isEmpty) return;
    await perform(
      () => controller.saveTodos(
        controller.todos
            .map(
              (row) => row['id'] == item['id']
                  ? {...row, 'text': value.trim()}
                  : row,
            )
            .toList(),
      ),
    );
  }

  /// 手机为待办来源；编辑/勾选/删除自动同步，无蓝牙时只保存，显式显示确认状态与重试入口。
  Widget todoPanel() => Column(
    crossAxisAlignment: CrossAxisAlignment.start,
    children: [
      const Text(
        '记件小事',
        style: TextStyle(fontSize: 17, fontWeight: FontWeight.w600),
      ),
      const SizedBox(height: 18),
      Row(
        children: [
          Expanded(
            child: TextField(
              controller: todoField,
              maxLength: 80,
              onSubmitted: (_) => addTodo(),
              decoration: const InputDecoration(
                hintText: '比如，下楼走走',
                counterText: '',
                border: OutlineInputBorder(),
              ),
            ),
          ),
          const SizedBox(width: 8),
          IconButton.filled(
            tooltip: '添加待办',
            onPressed: controller.busy ? null : addTodo,
            icon: const Icon(Icons.add),
          ),
        ],
      ),
      if (controller.todos.isEmpty)
        const Padding(
          padding: EdgeInsets.symmetric(vertical: 24),
          child: Text('先记一件小事，不用一下安排太多。'),
        ),
      ...controller.todos.map(
        (item) => Row(
          children: [
            Checkbox(
              value: item['done'] as bool,
              onChanged: controller.busy
                  ? null
                  : (value) => perform(
                      () => controller.saveTodos(
                        controller.todos
                            .map(
                              (v) => v['id'] == item['id']
                                  ? {...v, 'done': value!}
                                  : v,
                            )
                            .toList(),
                      ),
                    ),
            ),
            Expanded(
              child: Text(
                item['text'] as String,
                style: TextStyle(
                  decoration: item['done'] == true
                      ? TextDecoration.lineThrough
                      : null,
                ),
              ),
            ),
            IconButton(
              tooltip: '修改待办',
              onPressed: controller.busy ? null : () => editTodo(item),
              icon: const Icon(Icons.edit_outlined, size: 18),
            ),
            IconButton(
              tooltip: '删除待办',
              onPressed: controller.busy
                  ? null
                  : () => perform(
                      () => controller.saveTodos(
                        controller.todos
                            .where((v) => v['id'] != item['id'])
                            .toList(),
                      ),
                    ),
              icon: const Icon(Icons.close, size: 18),
            ),
          ],
        ),
      ),
      const SizedBox(height: 16),
      Row(
        children: [
          Expanded(
            child: Text(
              controller.todoState,
              style: const TextStyle(fontSize: 12, color: Color(0xff65715e)),
            ),
          ),
          TextButton.icon(
            onPressed:
                !controller.connected ||
                    controller.busy ||
                    controller.todoSyncing
                ? null
                : () => perform(controller.syncTodos),
            icon: controller.todoSyncing
                ? const SizedBox(
                    width: 14,
                    height: 14,
                    child: CircularProgressIndicator(strokeWidth: 1.5),
                  )
                : const Icon(Icons.sync, size: 17),
            label: Text(controller.todoSyncing ? '同步中' : '同步到大鹅'),
          ),
        ],
      ),
      if (controller.todoSyncError.isNotEmpty)
        Text(
          controller.todoSyncError,
          style: const TextStyle(fontSize: 11, color: Color(0xff786b49)),
        ),
      const Text(
        '手机保存完整清单；大鹅只显示未完成项，断开手机也能看。超过8项自动翻页。',
        style: TextStyle(fontSize: 11, color: Color(0xff65715e)),
      ),
    ],
  );

  /// 构建七日编辑页，编辑只影响手机草稿，点击同步才开始设备事务。
  Widget planner() => Column(
    crossAxisAlignment: CrossAxisAlignment.start,
    children: [
      const Text(
        '一周护肤',
        style: TextStyle(fontSize: 18, fontWeight: FontWeight.w600),
      ),
      const SizedBox(height: 16),
      Row(
        children: List.generate(
          7,
          (i) => Expanded(
            child: Padding(
              padding: const EdgeInsets.symmetric(horizontal: 2),
              child: ChoiceChip(
                label: Text(weekNames[i].substring(1)),
                labelPadding: EdgeInsets.zero,
                padding: const EdgeInsets.symmetric(
                  vertical: 12,
                  horizontal: 3,
                ),
                showCheckmark: false,
                selected: day == i,
                selectedColor: green,
                labelStyle: TextStyle(color: day == i ? paper : ink),
                onSelected: controller.busy
                    ? null
                    : (_) => setState(() => day = i),
              ),
            ),
          ),
        ),
      ),
      const SizedBox(height: 24),
      Text(
        '${weekNames[day]} · 晚间顺序',
        style: const TextStyle(fontSize: 18, fontWeight: FontWeight.w600),
      ),
      const SizedBox(height: 10),
      if (controller.plan[day].isEmpty)
        const Padding(
          padding: EdgeInsets.symmetric(vertical: 24),
          child: Text('今晚不安排。也可以添加你的第一步。'),
        ),
      ...controller.plan[day].asMap().entries.map(
        (entry) => Container(
          padding: const EdgeInsets.symmetric(vertical: 10),
          decoration: const BoxDecoration(
            border: Border(bottom: BorderSide(color: Color(0xffdcdcc9))),
          ),
          child: Row(
            children: [
              Text(
                '${entry.key + 1}'.padLeft(2, '0'),
                style: const TextStyle(fontSize: 22, color: Color(0xff859178)),
              ),
              const SizedBox(width: 10),
              Expanded(
                child: InkWell(
                  onTap: controller.busy ? null : () => editName(entry.key),
                  child: Padding(
                    padding: const EdgeInsets.symmetric(vertical: 12),
                    child: Text(entry.value),
                  ),
                ),
              ),
              IconButton(
                tooltip: '上移',
                visualDensity: VisualDensity.compact,
                icon: const Icon(Icons.arrow_upward, size: 18),
                onPressed: controller.busy || entry.key == 0
                    ? null
                    : () => move(entry.key, -1),
              ),
              IconButton(
                tooltip: '下移',
                visualDensity: VisualDensity.compact,
                icon: const Icon(Icons.arrow_downward, size: 18),
                onPressed:
                    controller.busy ||
                        entry.key == controller.plan[day].length - 1
                    ? null
                    : () => move(entry.key, 1),
              ),
              IconButton(
                tooltip: '删除',
                visualDensity: VisualDensity.compact,
                icon: const Icon(Icons.close, size: 18),
                onPressed: controller.busy ? null : () => move(entry.key, null),
              ),
            ],
          ),
        ),
      ),
      TextButton.icon(
        onPressed: controller.busy ? null : () => editName(null),
        icon: const Icon(Icons.add),
        label: const Text('添加一步'),
      ),
      const SizedBox(height: 16),
      const Text(
        '点名称修改，用 ↑ ↓ 调整顺序。\n修改会保存到手机，同步后才会更新大鹅。',
        style: TextStyle(fontSize: 12, height: 1.8, color: Color(0xff65715e)),
      ),
      const SizedBox(height: 28),
      FilledButton(
        onPressed: !controller.connected || controller.busy
            ? null
            : () => perform(controller.sync, '这一周已保存到大鹅，断开手机也能用'),
        child: Text(
          controller.progress.isNotEmpty ? controller.progress : '同步这一周到大鹅',
        ),
      ),
      const SizedBox(height: 12),
      Text(
        !controller.connected
            ? '请先到“小院”连接大鹅'
            : controller.synced
            ? '手机草稿与设备计划一致'
            : '有未同步的计划',
        style: const TextStyle(fontSize: 12),
      ),
    ],
  );

  /// 编辑专注结束提醒；预填设备文字，保存经BLE确认，API生成留在Mac，不把Key写入App。
  Future<void> editReminder() async {
    final field = TextEditingController(text: controller.reminderText);
    final result = await showDialog<String>(
      context: context,
      builder: (dialogContext) => AlertDialog(
        title: const Text('专注结束后说什么'),
        content: TextField(
          controller: field,
          maxLength: 28,
          maxLines: 2,
          decoration: const InputDecoration(hintText: '写一句想听到的提醒'),
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(dialogContext),
            child: const Text('取消'),
          ),
          FilledButton(
            onPressed: () => Navigator.pop(dialogContext, field.text),
            child: const Text('保存并生成'),
          ),
        ],
      ),
    );
    // 弹窗退场动画结束后再释放，避免TextField在过渡期间访问已销毁的控制器。
    await Future<void>.delayed(const Duration(milliseconds: 300));
    field.dispose();
    if (result == null || !mounted) return;
    final okay = await controller.run(() => controller.saveReminder(result));
    if (mounted) message(okay ? '文案已保存，声音生成后会自动同步' : controller.error);
  }

  /// 提醒配置面板；只读设备状态，无常驻录音；生成/同步失败仍保留旧声音。
  Widget reminderPanel() => Container(
    margin: const EdgeInsets.only(top: 24),
    padding: const EdgeInsets.all(18),
    decoration: BoxDecoration(
      color: meadow,
      borderRadius: BorderRadius.circular(16),
    ),
    child: Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        const Text(
          '专注结束提醒',
          style: TextStyle(fontSize: 17, fontWeight: FontWeight.w600),
        ),
        const SizedBox(height: 12),
        Text(
          controller.reminderText,
          style: const TextStyle(fontSize: 16, height: 1.6),
        ),
        const SizedBox(height: 8),
        Text(
          controller.reminderLabel,
          style: const TextStyle(fontSize: 12, height: 1.6),
        ),
        const SizedBox(height: 12),
        Row(
          children: [
            Expanded(
              child: OutlinedButton.icon(
                onPressed: controller.connected && !controller.busy
                    ? editReminder
                    : null,
                icon: const Icon(Icons.edit_outlined, size: 18),
                label: const Text('修改提醒文字'),
              ),
            ),
            IconButton(
              tooltip: '刷新声音状态',
              onPressed: controller.connected && !controller.busy
                  ? () => controller.run(controller.readReminder)
                  : null,
              icon: const Icon(Icons.refresh, size: 20),
            ),
          ],
        ),
        const Text(
          '生成时：大鹅用 USB 接 Macbook。声音存好后，手机和电脑都可以断开。',
          style: TextStyle(fontSize: 12, height: 1.7),
        ),
      ],
    ),
  );

  Future<void> readSharedWifi() async {
    if (!mounted) return;
    try {
      final network = await WifiCredentials.readImage('takeSharedImage');
      if (!mounted || network == null) return;
      sharedNetwork.value = network;
      if (!wifiDialogOpen) unawaited(editWifi());
    } on MissingPluginException {
      return;
    } catch (error) {
      message(wifiShareError(error));
    }
  }

  /// 系统分享与手动输入都走原有的蓝牙配网命令。取消或发送后释放输入。
  Future<void> editWifi() async {
    if (wifiDialogOpen) return;
    wifiDialogOpen = true;
    try {
      final network = await showDialog<WifiCredentials>(
        context: context,
        builder: (_) => WifiSetupDialog(
          controller: controller,
          sharedNetwork: sharedNetwork,
        ),
      );
      if (mounted && network != null) {
        await perform(
          () => controller.configureWifi(network.ssid, network.password),
        );
      }
    } finally {
      wifiDialogOpen = false;
      if (mounted) sharedNetwork.value = null;
    }
  }

  /// 配网状态来自设备真实回执；按钮只排队，不在手机伪造联网成功，错误通过现有perform提示。
  Widget wifiPanel() => Padding(
    padding: const EdgeInsets.symmetric(vertical: 20),
    child: Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        const Text(
          '大鹅联网',
          style: TextStyle(fontSize: 20, fontWeight: FontWeight.w600),
        ),
        const SizedBox(height: 8),
        Text(controller.connected ? controller.wifiState : '先通过蓝牙连接大鹅'),
        const SizedBox(height: 12),
        Wrap(
          spacing: 8,
          runSpacing: 8,
          children: [
            OutlinedButton.icon(
              icon: const Icon(Icons.wifi),
              label: Text(controller.wifiLinked ? '更换 Wi-Fi' : '连接 Wi-Fi'),
              onPressed:
                  controller.connected &&
                      !controller.busy &&
                      !controller.wifiWorking
                  ? editWifi
                  : null,
            ),
            PopupMenuButton<VoidCallback>(
              tooltip: '联网选项',
              enabled: controller.connected,
              onSelected: (action) => action(),
              itemBuilder: (_) => [
                PopupMenuItem(
                  value: controller.refreshWifi,
                  child: const Text('刷新状态'),
                ),
                PopupMenuItem(
                  enabled: !controller.wifiWorking,
                  value: () => perform(controller.testWifi),
                  child: const Text('测试云端接口'),
                ),
                PopupMenuItem(
                  enabled: !controller.wifiWorking,
                  value: () => perform(controller.forgetWifi),
                  child: const Text('清除配网'),
                ),
              ],
            ),
          ],
        ),
      ],
    ),
  );

  /// 构建动作面板；只有实际连接且设备确认命令后才改变页面动作。
  Widget pet() => Column(
    crossAxisAlignment: CrossAxisAlignment.start,
    children: [
      heading('嘎？你来找我玩啦。', '逗鹅玩'),
      GooseGarden(action: action),
      const SizedBox(height: 24),
      GridView.count(
        crossAxisCount: 2,
        shrinkWrap: true,
        physics: const NeverScrollableScrollPhysics(),
        mainAxisSpacing: 12,
        crossAxisSpacing: 12,
        childAspectRatio: 1.7,
        children: [
          for (final item in [
            ('wing', '拍翅膀', Icons.auto_awesome_outlined),
            ('bow', '低头瞅瞅', Icons.keyboard_arrow_down),
            ('walk', '去溜达', Icons.swap_horiz),
            ('idle', '歇一会儿', Icons.nightlight_outlined),
          ])
            OutlinedButton(
              onPressed: !controller.connected || controller.busy
                  ? null
                  : () async {
                      final okay = await controller.run(
                        () => controller.action(item.$1),
                      );
                      if (okay && mounted) {
                        setState(() => action = item.$1);
                        message('大鹅收到啦，动作约持续 8 秒');
                      } else if (controller.error.isNotEmpty) {
                        message(controller.error);
                      }
                    },
              style: OutlinedButton.styleFrom(
                backgroundColor: meadow,
                foregroundColor: green,
                shape: RoundedRectangleBorder(
                  borderRadius: BorderRadius.circular(13),
                ),
                side: const BorderSide(color: Color(0xffc6d1b9)),
              ),
              child: Column(
                mainAxisAlignment: MainAxisAlignment.center,
                children: [
                  Icon(item.$3, size: 27),
                  const SizedBox(height: 8),
                  Text(item.$2),
                ],
              ),
            ),
        ],
      ),
      reminderPanel(),
      wifiPanel(),
      const SizedBox(height: 22),
      Text(
        controller.connected
            ? '点一下，桌上那只大鹅就会动起来。\n动作结束后，它会继续自己的散步。'
            : '先到“小院”连接大鹅，再来找它玩。',
        style: const TextStyle(fontSize: 12, height: 1.8),
      ),
    ],
  );

  /// 返回三页导航及滚动内容，兼顾小屏和系统字体放大；加载/错误状态始终可见。
  @override
  Widget build(BuildContext context) => Scaffold(
    body: SafeArea(
      child: Column(
        children: [
          if (controller.busy) const LinearProgressIndicator(minHeight: 2),
          Expanded(
            child: SingleChildScrollView(
              key: ValueKey(page),
              padding: const EdgeInsets.fromLTRB(22, 16, 22, 30),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  if (controller.error.isNotEmpty)
                    Container(
                      margin: const EdgeInsets.only(bottom: 12),
                      padding: const EdgeInsets.fromLTRB(12, 8, 4, 8),
                      decoration: BoxDecoration(
                        color: meadow,
                        borderRadius: BorderRadius.circular(12),
                      ),
                      child: Row(
                        children: [
                          const Icon(
                            Icons.info_outline,
                            color: Color(0xff65715e),
                            size: 18,
                          ),
                          const SizedBox(width: 8),
                          Expanded(
                            child: Text(
                              controller.error,
                              style: const TextStyle(
                                color: ink,
                                fontSize: 13,
                                height: 1.5,
                              ),
                            ),
                          ),
                          IconButton(
                            tooltip: '收起提示',
                            onPressed: () =>
                                setState(() => controller.error = ''),
                            icon: const Icon(Icons.close, size: 16),
                          ),
                        ],
                      ),
                    ),
                  [home, arrangements, pet][page](),
                ],
              ),
            ),
          ),
        ],
      ),
    ),
    bottomNavigationBar: NavigationBar(
      backgroundColor: paper,
      indicatorColor: meadow,
      selectedIndex: page,
      onDestinationSelected: (value) {
        setState(() => page = value);
        if (value == 1 &&
            arrangeTab == 0 &&
            controller.connected &&
            !controller.busy) {
          unawaited(perform(controller.refreshCodex));
        }
      },
      destinations: const [
        NavigationDestination(icon: Icon(Icons.home_outlined), label: '小院'),
        NavigationDestination(
          icon: Icon(Icons.format_list_bulleted),
          label: '安排',
        ),
        NavigationDestination(icon: Icon(Icons.pets_outlined), label: '逗鹅'),
      ],
    ),
  );
}

/// App里的像素鹅小院；读取已获用户授权的原精灵图，不依赖网络。
class GooseGarden extends StatefulWidget {
  final String action;

  /// action 为 walk/wing/bow/idle，默认绘制散步；无异常。
  const GooseGarden({super.key, required this.action});
  @override
  State<GooseGarden> createState() => _GooseGardenState();
}

class _GooseGardenState extends State<GooseGarden> {
  ui.Image? image;
  Timer? timer;
  int tick = 0;

  /// 加载精灵表，失败保持可见小院；每200ms推进像素动作，组件销毁后释放。
  @override
  void initState() {
    super.initState();
    load();
    timer = Timer.periodic(const Duration(milliseconds: 200), (_) {
      if (mounted && !MediaQuery.of(context).disableAnimations) {
        setState(() => tick++);
      }
    });
  }

  /// 从应用assets解码图片；异步完成时检查mounted，返回void，加载失败仅记录日志。
  Future<void> load() async {
    try {
      final data = await rootBundle.load('assets/goose-spritesheet.png');
      final codec = await ui.instantiateImageCodec(data.buffer.asUint8List());
      final frame = await codec.getNextFrame();
      codec.dispose();
      if (mounted) {
        setState(() => image = frame.image);
      } else {
        frame.image.dispose();
      }
    } catch (_) {
      AppLog.write('SPRITE_LOAD_ERROR');
    }
  }

  /// 停止动画并释放解码图像，无异常。
  @override
  void dispose() {
    timer?.cancel();
    image?.dispose();
    super.dispose();
  }

  /// 用受约束的2:1场景保持设计稿比例，返回可访问的动画说明。
  @override
  Widget build(BuildContext context) => Semantics(
    label:
        '大鹅在小院里${widget.action == 'wing'
            ? '拍翅膀'
            : widget.action == 'bow'
            ? '低头找吃的'
            : '散步'}',
    child: AspectRatio(
      aspectRatio: 1.85,
      child: ClipRRect(
        borderRadius: const BorderRadius.vertical(
          top: Radius.circular(65),
          bottom: Radius.circular(12),
        ),
        child: ColoredBox(
          color: meadow,
          child: CustomPaint(
            painter: GardenPainter(image, tick, widget.action),
          ),
        ),
      ),
    ),
  );
}

/// 将简洁小院线稿与原鹅精灵合成；尺寸来自画布，图片只读。
class GardenPainter extends CustomPainter {
  final ui.Image? image;
  final int tick;
  final String action;

  /// 保存当前帧输入，不执行I/O，无异常。
  GardenPainter(this.image, this.tick, this.action);

  /// 将400×216场景缩放至组件尺寸，动作行与设备精灵表一致，无返回值。
  @override
  void paint(Canvas canvas, Size size) {
    canvas.save();
    canvas.scale(size.width / 400, size.height / 216);
    final pen = Paint()
      ..color = const Color(0xff738667)
      ..style = PaintingStyle.stroke
      ..strokeWidth = 1.5;
    final path = Path()
      ..moveTo(18, 183)
      ..lineTo(382, 183)
      ..moveTo(27, 115)
      ..lineTo(77, 76)
      ..lineTo(125, 115)
      ..close()
      ..moveTo(38, 115)
      ..lineTo(38, 170)
      ..lineTo(113, 170)
      ..lineTo(113, 115)
      ..moveTo(74, 170)
      ..lineTo(74, 135)
      ..lineTo(95, 135)
      ..lineTo(95, 170)
      ..moveTo(321, 108)
      ..lineTo(321, 167)
      ..moveTo(310, 167)
      ..lineTo(330, 167)
      ..moveTo(303, 72)
      ..lineTo(317, 60)
      ..lineTo(335, 60)
      ..lineTo(335, 71)
      ..lineTo(347, 71)
      ..lineTo(347, 99)
      ..lineTo(325, 114)
      ..lineTo(300, 97)
      ..close();
    canvas.drawPath(path, pen);
    canvas.drawRect(const Rect.fromLTWH(47, 126, 18, 18), pen);
    canvas.drawOval(const Rect.fromLTWH(267, 170, 93, 25), pen);
    canvas.drawRect(const Rect.fromLTWH(249, 130, 35, 19), pen);
    canvas.drawLine(const Offset(246, 139), const Offset(289, 139), pen);
    canvas.drawLine(const Offset(253, 149), const Offset(249, 163), pen);
    canvas.drawLine(const Offset(281, 149), const Offset(286, 163), pen);
    final bubble = RRect.fromRectAndRadius(
      const Rect.fromLTWH(131, 28, 194, 32),
      const Radius.circular(8),
    );
    canvas.drawRRect(bubble, Paint()..color = paper);
    canvas.drawRRect(bubble, pen);
    final text = TextPainter(
      text: TextSpan(
        text: action == 'wing'
            ? '嘎！伸个懒腰。'
            : action == 'bow'
            ? '瞅瞅，有啥好吃的？'
            : action == 'idle'
            ? '歇会儿，陪着你。'
            : '今晚也要好好照顾自己。',
        style: const TextStyle(color: ink, fontSize: 12),
      ),
      textDirection: TextDirection.ltr,
    )..layout(maxWidth: 182);
    text.paint(canvas, const Offset(139, 36));
    if (image != null) {
      final row = action == 'wing'
          ? 3
          : action == 'bow'
          ? 5
          : action == 'idle'
          ? 0
          : 1;
      final count = action == 'wing'
          ? 4
          : action == 'idle'
          ? 1
          : 8;
      final column = tick % count;
      final x = action == 'walk' ? 125 + math.sin(tick / 12) * 30 : 140.0;
      canvas.drawImageRect(
        image!,
        Rect.fromLTWH(column * 192.0, row * 208.0, 192, 208),
        Rect.fromLTWH(x, 85, 108, 117),
        Paint()..filterQuality = FilterQuality.none,
      );
    }
    canvas.restore();
  }

  /// 输入帧变化或精灵加载完成时重绘；无副作用，无异常。
  @override
  bool shouldRepaint(GardenPainter oldDelegate) =>
      oldDelegate.image != image ||
      oldDelegate.tick != tick ||
      oldDelegate.action != action;
}

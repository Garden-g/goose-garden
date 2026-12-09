import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:math' as math;
import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';
import 'package:flutter_blue_plus/flutter_blue_plus.dart';
import 'package:permission_handler/permission_handler.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'app_log.dart';
import 'plan.dart';
import 'todo.dart';

/// 仅含显示元数据的Codex条目；不接收正文或文件路径。
class CodexEntry {
  final String id, title, project, state;
  final bool ignored;
  const CodexEntry({
    required this.id,
    required this.title,
    required this.project,
    required this.state,
    required this.ignored,
  });

  /// 校验Macbook经大鹅回传的JSON；坏字段抛FormatException，不猜测忽略是否成功。
  factory CodexEntry.fromJson(dynamic item) {
    if (item is! Map ||
        item['id'] is! String ||
        !RegExp(r'^[0-9a-fA-F-]{36}$').hasMatch(item['id']) ||
        item['title'] is! String ||
        item['project'] is! String ||
        item['ignored'] is! bool ||
        ![
          'running',
          'review',
          'waiting',
          'followup',
          'overdue',
        ].contains(item['state'])) {
      throw const FormatException('Codex列表不完整，请刷新');
    }
    return CodexEntry(
      id: item['id'],
      title: item['title'],
      project: item['project'],
      state: item['state'],
      ignored: item['ignored'],
    );
  }

  /// 只有已读后的跟进提醒可撤下；运行、待回答、待查看都必须保留。
  bool get canDismiss => state == 'followup' || state == 'overdue';

  String get label => ignored
      ? '不再提醒'
      : switch (state) {
          'running' => '正在运行',
          'review' => '待查看',
          'waiting' => '等你回答',
          'overdue' => '已过30分钟',
          _ => '待跟进',
        };
}

/// 管理本地草稿及唯一 BLE 连接；设备未确认并回读一致前绝不显示同步成功。
class GooseController extends ChangeNotifier {
  String wifiState = '尚未读取 Wi-Fi 状态';
  bool wifiWorking = false, wifiAvailable = false;
  bool wifiLinked = false;
  bool _wifiPolling = false;

  /// 可替换的WiFi命令边界；生产复用真实蓝牙写队列，测试可注入固定回执，无密码日志。
  @visibleForTesting
  Future<List<String>> wifiRequest(String command) => _command(command);

  /// 从设备获取实际WiFi/HTTPS状态；无参数，无返回值，旧固件或断线只更新提示，不断开蓝牙。
  Future<void> refreshWifi() async {
    if (!connected || _wifiPolling || _disposed || !_foreground) return;
    _wifiPolling = true;
    try {
      final reply = await wifiRequest('W|status');
      if (reply.length != 5 || reply[0] != 'WIFI') {
        throw const FormatException('Wi-Fi 状态不完整');
      }
      final phase = int.parse(reply[1]), http = int.parse(reply[3]);
      final linked = reply[2] == '1', failure = int.parse(reply[4]);
      wifiAvailable = true;
      wifiLinked = linked;
      wifiWorking = phase == 1 || phase == 3;
      wifiState = switch (phase) {
        0 => '尚未配置 Wi-Fi',
        1 => '正在连接 Wi-Fi…',
        3 => 'Wi-Fi 已连接 · 正在测试云端接口…',
        4 when linked => 'Wi-Fi 已连接 · 云端接口已通过',
        5 when failure == 1 => 'Wi-Fi 未连上，请检查名称、密码和 2.4GHz 网络',
        5 when failure == 2 => 'Wi-Fi 已连接，请重连蓝牙校时后再测试',
        5 when failure == 4 => 'Wi-Fi 已连接，但设备未能保存配置，请重试',
        5 => 'Wi-Fi 已连接 · 云端测试未通过（$http）',
        _ => linked ? 'Wi-Fi 已连接' : 'Wi-Fi 已断开，等待重连',
      };
    } catch (_) {
      wifiAvailable = false;
      wifiLinked = false;
      wifiWorking = false;
      wifiState = '暂时读不到 Wi-Fi 状态，请确认固件已更新并刷新';
    } finally {
      _wifiPolling = false;
      if (!_disposed) notifyListeners();
    }
  }

  /// 蓝牙发送配网并立即返回；ssid/password为用户输入，只在设备保存，校验/蓝牙失败抛异常。
  Future<void> configureWifi(String ssid, String password) async {
    final name = utf8.encode(ssid), secret = utf8.encode(password);
    if (name.isEmpty ||
        name.length > 32 ||
        name.contains(0) ||
        secret.contains(0) ||
        (secret.isNotEmpty && (secret.length < 8 || secret.length > 64))) {
      throw const FormatException('Wi-Fi 名称为1～32字节，密码为8～64字节；开放网络可留空');
    }
    if (secret.length == 64 &&
        !RegExp(r'^[0-9a-fA-F]{64}$').hasMatch(password)) {
      throw const FormatException('64位密码必须是十六进制密钥，普通密码最多63字节');
    }
    await wifiRequest(
      'W|join|${hexEncode(name)}|${secret.isEmpty ? '-' : hexEncode(secret)}',
    );
    wifiWorking = true;
    wifiState = '正在连接 Wi-Fi…';
    AppLog.write('WIFI_CONFIG_QUEUED');
    notifyListeners();
  }

  /// 触发板子重新测试固定HTTPS地址；返回时仅代表已排队，结果由refreshWifi确认，失败抛异常。
  Future<void> testWifi() async {
    await wifiRequest('W|test');
    wifiWorking = true;
    wifiState = '正在测试云端接口…';
    AppLog.write('WIFI_CLOUD_TEST_QUEUED');
    notifyListeners();
  }

  /// 清除设备WiFi配置并关闭WiFi；不修改蓝牙/待办/护肤数据，失败抛异常。
  Future<void> forgetWifi() async {
    await wifiRequest('W|forget');
    wifiState = '正在清除 Wi-Fi 配置…';
    notifyListeners();
  }

  WeekPlan plan = List.generate(7, (_) => ['优色林', 'A醇', 'PM乳']);
  bool busy = false, ready = false, connected = false, hasLocal = false;
  String state = '未连接', error = '', progress = '';
  int? battery, remoteHash;
  List<ScanResult> devices = [];
  BluetoothDevice? _device;
  BluetoothCharacteristic? _rx;
  StreamSubscription<List<int>>? _notifications;
  StreamSubscription<BluetoothConnectionState>? _connection;
  StreamSubscription<List<ScanResult>>? _scan;
  StreamSubscription<BluetoothAdapterState>? _adapter;
  final Map<String, Completer<List<String>>> _requests = {};
  String _buffer = '';
  int _id = 0;
  bool _legacyAndroid = false;
  SharedPreferences? _prefs;
  Future<void> _localSave = Future.value();
  Future<void> _writes = Future.value();
  Timer? _voiceTimer;
  bool _voicePolling = false, _disposed = false;
  String voiceState = 'IDLE';
  int voiceId = 0;
  bool voiceHostReady = false;
  DateTime? _voiceStarted;
  String? _lastDeviceId;
  Timer? _reconnectTimer;
  bool _foreground = true, _autoAllowed = true, _connecting = false;
  int _retryCount = 0;

  List<CodexEntry> codexItems = [];
  bool codexLoaded = false;
  List<Map<String, dynamic>> todos = [];
  String todoState = '连接大鹅后自动同步', todoSyncError = '';
  bool todoSyncing = false, todoDirty = true;
  int _todoRevision = 0;
  Future<void>? _todoInFlight;

  /// 独立测试入口；生产仍走同一个BLE写队列，不经过Macbook。
  @visibleForTesting
  Future<List<String>> todoRequest(String command) => _command(command);

  /// 可替换的协议入口；生产走唯一BLE连接，测试可隔离模拟请求/半包/失败。
  @visibleForTesting
  Future<List<String>> codexRequest(String command) => _command(command);

  /// 手机→大鹅→Macbook往返；只收CRC已提交结果，超时/断线/后台中止时抛异常，绝不假成功。
  Future<Map<String, dynamic>> _codexTransfer(
    String operation,
    String value,
  ) async {
    final started = await codexRequest('X|$operation|$value');
    if (started.length != 2 || started[0] != 'CODEX_JOB') {
      throw StateError('请更新大鹅Codex固件');
    }
    final token = int.parse(started[1]);
    final bytes = <int>[];
    int? total;
    final deadline = DateTime.now().add(const Duration(seconds: 40));
    while (total == null || bytes.length < total) {
      if (!_foreground || !connected) throw StateError('连接已中断，请重新打开安排页刷新');
      if (DateTime.now().isAfter(deadline)) {
        throw StateError('Macbook暂未应答，请确认大鹅与Macbook已连接');
      }
      final reply = await codexRequest('X|poll|$token|${bytes.length}');
      if (reply.length == 1 && reply[0] == 'CODEX_WAIT') {
        await Future<void>.delayed(const Duration(milliseconds: 450));
        continue;
      }
      if (reply.length != 4 || reply[0] != 'CODEX_DATA') {
        throw StateError('Codex结果不完整，请刷新');
      }
      final length = int.parse(reply[1]), offset = int.parse(reply[2]);
      if (length < 1 ||
          length > 2048 ||
          (total != null && total != length) ||
          offset != bytes.length) {
        throw StateError('Codex结果校验失败');
      }
      final chunk = hexDecode(reply[3]);
      if (chunk.isEmpty ||
          chunk.length > 48 ||
          bytes.length + chunk.length > length) {
        throw StateError('Codex结果偏移不一致');
      }
      total = length;
      bytes.addAll(chunk);
    }
    final result = jsonDecode(utf8.decode(bytes));
    if (result is! Map<String, dynamic> || result['ok'] != true) {
      throw StateError(
        result is Map && result['error'] is String
            ? result['error']
            : 'Macbook未能完成操作',
      );
    }
    return result;
  }

  /// 分页读取全部当前/已忽略条目；无设备直连Mac网络要求，列表完整读完才替换旧快照。
  Future<void> refreshCodex() async {
    final entries = <CodexEntry>[];
    int offset = 0, total = 1;
    while (offset < total) {
      final page = await _codexTransfer('list', '$offset');
      if (page['items'] is! List ||
          page['total'] is! int ||
          page['offset'] != offset) {
        throw StateError('Codex目录页无效');
      }
      total = page['total'];
      if (total < 0 || total > 4096) throw StateError('Codex目录过大');
      final rows = (page['items'] as List).map(CodexEntry.fromJson).toList();
      if (rows.isEmpty && offset < total) throw StateError('Codex列表有变化，请刷新');
      entries.addAll(rows);
      offset += rows.length;
    }
    final unique = <String, CodexEntry>{
      for (final item in entries) item.id: item,
    };
    codexItems = unique.values.toList();
    codexLoaded = true;
    notifyListeners();
    AppLog.write('CODEX_LIST_READ count=${codexItems.length}');
  }

  /// 撤下这一轮提醒；等Mac处理和板端快照ACK后才移除手机显示，不归档/删除Codex对话。
  Future<void> dismissCodex(CodexEntry entry) async {
    if (!entry.canDismiss ||
        codexItems.any((item) => item.id == entry.id && !item.canDismiss)) {
      throw StateError('正在运行、等你回答和待查看的对话不能撤下，请刷新状态');
    }
    await _codexTransfer('ignore', entry.id);
    codexItems = codexItems.where((item) => item.id != entry.id).toList();
    notifyListeners();
    AppLog.write('CODEX_DISMISS_CONFIRMED');
  }

  /// 先原子保存手机完整列表，再尝试蓝牙；设备失败保留手机修改/待同步标记，不误报成功。
  Future<void> saveTodos(List<Map<String, dynamic>> next) async {
    final clean = normalizeTodos(next);
    _prefs ??= await SharedPreferences.getInstance();
    if (!await _prefs!.setString('todos-v1', jsonEncode(clean))) {
      throw StateError('手机待办未保存，请重试');
    }
    todos = clean;
    _todoRevision++;
    todoDirty = true;
    todoSyncError = '';
    todoState = connected ? '手机已保存，正在同步…' : '已保存在手机 · 连上后自动同步';
    notifyListeners();
    AppLog.write('TODO_LOCAL_SAVED count=${todos.length}');
    if (connected) await _autoSyncTodos();
  }

  /// 自动同步的错误由待办状态提示；保留dirty供重连/5秒轮询重试，不影响有效蓝牙连接。
  Future<void> _autoSyncTodos() async {
    if (!connected || !todoDirty || todoSyncing || !_foreground) return;
    try {
      await syncTodos();
    } catch (e) {
      AppLog.write('TODO_SYNC_PENDING type=${e.runtimeType}');
    }
  }

  /// 同一时刻仅一个待办事务；并发编辑由内部版本循环补齐，调用方共享Future，无并行覆盖。
  Future<void> syncTodos() {
    if (_todoInFlight != null) return _todoInFlight!;
    final job = _syncTodosLoop().whenComplete(() {
      _todoInFlight = null;
    });
    _todoInFlight = job;
    return job;
  }

  /// 传完整快照并逐字节回读；hash/偏移/保存任一不符抛StateError，只有当前手机版本一致才标已同步。
  Future<void> _syncTodosLoop() async {
    if (!connected) throw StateError('请先连接大鹅');
    todoSyncing = true;
    todoSyncError = '';
    if (!_disposed) notifyListeners();
    try {
      do {
        final revision = _todoRevision;
        final bytes = encodeTodos(todos);
        final hash = planHash(bytes);
        todoState = '正在同步待办…';
        final meta = await todoRequest('O|meta');
        if (meta.length != 5 || meta[0] != 'TODO' || meta[1] != '1') {
          throw StateError('请更新大鹅固件后再同步待办');
        }
        if (int.tryParse(meta[2]) != bytes.length ||
            int.tryParse(meta[3]) != hash) {
          final opened = await todoRequest('O|begin|${bytes.length}|$hash');
          if (!listEquals(opened, ['TODO_BEGIN'])) {
            throw StateError('设备尚未开始接收待办');
          }
          for (int offset = 0; offset < bytes.length; offset += 80) {
            final end = math.min(offset + 80, bytes.length);
            final reply = await todoRequest(
              'O|data|$offset|${hexEncode(bytes.sublist(offset, end))}',
            );
            if (reply.length != 2 ||
                reply[0] != 'TODO_DATA' ||
                int.tryParse(reply[1]) != end) {
              throw StateError('待办接收位置不一致');
            }
          }
          final saved = await todoRequest('O|commit');
          if (saved.length != 2 ||
              saved[0] != 'TODO_SAVED' ||
              int.tryParse(saved[1]) != hash) {
            throw StateError('设备没有确认保存待办');
          }
        }
        final readback = <int>[];
        while (readback.length < bytes.length) {
          final reply = await todoRequest('O|read|${readback.length}');
          if (reply.length != 3 ||
              reply[0] != 'TODO_BYTES' ||
              int.tryParse(reply[1]) != readback.length) {
            throw StateError('待办回读位置不一致');
          }
          final block = hexDecode(reply[2]);
          if (block.isEmpty ||
              block.length > 80 ||
              readback.length + block.length > bytes.length) {
            throw StateError('待办回读长度不一致');
          }
          readback.addAll(block);
        }
        if (!listEquals(bytes, readback)) throw StateError('待办回读内容不一致，请重试');
        todoDirty = revision != _todoRevision;
        if (!todoDirty) {
          todoState = '已同步到大鹅 · ${bytes[1]}项未完成';
          AppLog.write(
            'TODO_SYNC_VERIFIED count=${bytes[1]} bytes=${bytes.length} hash=$hash',
          );
        }
      } while (todoDirty && connected && _foreground);
    } catch (e) {
      todoDirty = true;
      todoState = '手机已保存 · 等待同步';
      todoSyncError = '同步未完成，连接后会自动重试';
      rethrow;
    } finally {
      todoSyncing = false;
      if (!_disposed) notifyListeners();
    }
  }

  int focusPhase = 0, focusSeconds = 1500, focusMinutes = 25;
  bool focusAvailable = false, _focusPolling = false;

  /// 当前设备状态对应的操作名；不在手机另开倒计时，以设备回读作为唯一事实。
  String get focusActionLabel => switch (focusPhase) {
    1 || 4 => '暂停',
    2 => '继续',
    3 => '休息 5 分钟',
    5 => '回到小院',
    _ => '开始专注',
  };

  /// 格式化板端回读的剩余秒数，无副作用。
  String get focusClock =>
      '${(focusSeconds ~/ 60).toString().padLeft(2, '0')}:${(focusSeconds % 60).toString().padLeft(2, '0')}';

  /// 首页短提示，未连接不把上次快照当成实时进度。
  String get focusNote => !connected
      ? '连接后读取设备进度'
      : switch (focusPhase) {
          1 => '专注中 · KEY 暂停，长按取消',
          2 => '已暂停 · 再按 KEY 继续',
          3 => '专注结束 · 可以休息 5 分钟',
          4 => '休息中 · 到点会轻声提醒',
          5 => '休息结束 · 回小院再开始',
          _ => '按一下设备 KEY，开始 $focusMinutes 分钟',
        };

  /// 读取/操作设备番茄钟；operation为get/press/reset/set，minutes仅set使用。坏回执/断线抛异常。
  Future<void> focusCommand(String operation, {int? minutes}) async {
    final reply = await _command(
      'P|$operation${minutes == null ? '' : '|$minutes'}',
    );
    if (reply.length != 4 || reply.first != 'FOCUS') {
      throw StateError('请更新大鹅番茄钟固件');
    }
    final phase = int.parse(reply[1]),
        seconds = int.parse(reply[2]),
        duration = int.parse(reply[3]);
    if (phase < 0 ||
        phase > 5 ||
        seconds < 0 ||
        seconds > 1800 ||
        (duration != 25 && duration != 30)) {
      throw StateError('设备番茄钟状态不完整');
    }
    focusPhase = phase;
    focusSeconds = seconds;
    focusMinutes = duration;
    focusAvailable = true;
    if (!_disposed) notifyListeners();
    if (operation != 'get') {
      AppLog.write('FOCUS_CONTROL $operation phase=$phase');
    }
  }

  /// 前台每秒轻量回读一次，后台/忙碌/上次未结束时跳过；失败不重置设备或伪造成功。
  Future<void> refreshFocus() async {
    if (!connected || !_foreground || busy || _disposed || _focusPolling) {
      return;
    }
    _focusPolling = true;
    try {
      await focusCommand('get');
    } catch (_) {
      AppLog.write('FOCUS_READ_RETRY');
    } finally {
      _focusPolling = false;
    }
  }

  String reminderText = '专注结束啦，起来活动一下吧。', reminderStatus = 'UNKNOWN';
  Timer? _reminderTimer;
  bool _reminderPolling = false;

  /// 提醒状态的中文说明；旧声音在新声音保存完成前持续有效。
  String get reminderLabel => switch (reminderStatus) {
    'READY' => '声音已保存到大鹅，到点离线播放',
    'GENERATING' => '豆包正在生成声音…',
    'SYNCING' => '正在把声音存进大鹅…',
    'ERROR' => '生成或同步未完成，仍使用原来的声音',
    'PENDING' => '文案已保存，等待 Macbook 生成声音',
    _ => '连接大鹅后读取提醒设置',
  };

  /// 解析设备回读；result为已验证业务回执，非法格式抛StateError，不用手机草稿覆盖设备值。
  void _readReminderReply(List<String> result) {
    if (result.length != 3 || result.first != 'REMINDER') {
      throw StateError('请更新大鹅固件');
    }
    final hex = result[2];
    if (hex.length.isOdd || hex.length > 168) throw StateError('提醒数据不完整');
    final bytes = <int>[
      for (var i = 0; i < hex.length; i += 2)
        int.parse(hex.substring(i, i + 2), radix: 16),
    ];
    reminderText = utf8.decode(bytes);
    reminderStatus = result[1];
    notifyListeners();
  }

  /// 读取已保存的文案和生成状态；BLE失败向调用方抛异常，不访问API凭证或手机麦克风。
  Future<void> readReminder() async {
    _readReminderReply(await _command('F|get'));
  }

  /// 保存28字以内提醒；text为用户输入，设备确认后启动最多90秒的前台状态回读；失败抛异常。
  Future<void> saveReminder(String text) async {
    text = text.trim();
    if (text.isEmpty ||
        text.runes.length > 28 ||
        utf8.encode(text).length > 84 ||
        text.runes.any((c) => c < 32)) {
      throw StateError('请填写1～28个字，不要换行');
    }
    final hex = utf8
        .encode(text)
        .map((c) => c.toRadixString(16).padLeft(2, '0'))
        .join();
    _readReminderReply(await _command('F|set|$hex'));
    AppLog.write('REMINDER_TEXT_SAVED');
    _reminderTimer?.cancel();
    int ticks = 0;
    _reminderTimer = Timer.periodic(const Duration(seconds: 2), (_) async {
      if (_disposed ||
          !connected ||
          !_foreground ||
          ++ticks > 45 ||
          reminderStatus == 'READY') {
        _reminderTimer?.cancel();
        return;
      }
      if (_reminderPolling) return;
      _reminderPolling = true;
      try {
        await readReminder();
      } catch (_) {
        AppLog.write('REMINDER_POLL_RETRY');
      } finally {
        _reminderPolling = false;
      }
    });
  }

  /// 上次经过协议验证的设备标识；未连接过返回null，不包含任何计划内容。
  @visibleForTesting
  String? get rememberedDeviceId => _lastDeviceId;

  /// 仅在握手成功后记住设备；id为平台设备标识，存储失败只记日志，不断开有效连接。
  @visibleForTesting
  Future<void> rememberDevice(String id) async {
    _lastDeviceId = id;
    try {
      _prefs ??= await SharedPreferences.getInstance();
      if (!await _prefs!.setString('last-goose-id-v1', id)) {
        throw StateError('Device identity was not saved');
      }
      AppLog.write('BLE_DEVICE_REMEMBERED');
    } catch (_) {
      AppLog.write('BLE_DEVICE_REMEMBER_FAILED');
    }
  }

  /// 读取已授予的权限，不弹权限框；返回能否访问蓝牙，平台错误交给自动连接入口处理。
  @visibleForTesting
  Future<bool> restoreBluetoothAccess() async {
    if (Platform.isAndroid) {
      final sdk =
          await const MethodChannel(
            'goose/platform',
          ).invokeMethod<int>('sdkInt') ??
          31;
      _legacyAndroid = sdk <= 30;
      final permissions = sdk >= 31
          ? [Permission.bluetoothScan, Permission.bluetoothConnect]
          : [Permission.locationWhenInUse];
      for (final permission in permissions) {
        if (!await permission.isGranted) return false;
      }
    } else if (Platform.isIOS) {
      if (!await Permission.bluetooth.isGranted) return false;
    } else {
      return false;
    }
    _watchAdapter();
    return await FlutterBluePlus.adapterState
            .where((value) => value != BluetoothAdapterState.unknown)
            .first
            .timeout(const Duration(seconds: 6)) ==
        BluetoothAdapterState.on;
  }

  /// 复用唯一蓝牙状态订阅；关闭时保留设备记忆，开启时恢复前台自动连接，无异常。
  void _watchAdapter() {
    _adapter ??= FlutterBluePlus.adapterState.listen((value) {
      if (_disposed) return;
      if (value == BluetoothAdapterState.off) {
        _reconnectTimer?.cancel();
        if (connected) _clearConnection('蓝牙已关闭，打开后自动连接');
      } else if (value == BluetoothAdapterState.on) {
        _retryCount = 0;
        _scheduleReconnect(Duration.zero);
      }
    }, onError: (Object _) => AppLog.write('BLE_ADAPTER_STATE_ERROR'));
  }

  /// App前后台变化入口；active为是否回到前台，无返回值/异常，不自动开启录音。
  void setForeground(bool active) {
    _foreground = active;
    _reconnectTimer?.cancel();
    if (active) {
      _retryCount = 0;
      _scheduleReconnect(Duration.zero);
      if (connected) unawaited(refreshFocus());
    }
  }

  /// 安排一次重连；delay为等待时间，仅前台、非主动断开、非忙碌时执行，避免后台轮询。
  void _scheduleReconnect([Duration? delay]) {
    _reconnectTimer?.cancel();
    if (_disposed ||
        !_foreground ||
        !_autoAllowed ||
        _lastDeviceId == null ||
        connected ||
        _connecting) {
      return;
    }
    const seconds = [2, 5, 10, 20, 30];
    final wait = delay ?? Duration(seconds: seconds[math.min(_retryCount, 4)]);
    _reconnectTimer = Timer(wait, () => unawaited(reconnectRemembered()));
  }

  /// 以保存的设备标识恢复连接；id为该平台标识，协议/超时异常由重连入口捕获。
  @visibleForTesting
  Future<void> connectRememberedDevice(String id) =>
      connect(BluetoothDevice.fromId(id));

  /// 尝试连接唯一记住的设备；失败安静退避重试，无异常向UI传播，不搜索或连接陌生设备。
  @visibleForTesting
  Future<void> reconnectRemembered() async {
    if (_disposed ||
        !_foreground ||
        !_autoAllowed ||
        connected ||
        _connecting ||
        _lastDeviceId == null) {
      return;
    }
    if (busy) {
      _scheduleReconnect();
      return;
    }
    _connecting = true;
    busy = true;
    try {
      if (!await restoreBluetoothAccess()) {
        _retryCount = 0;
        state = '等待蓝牙开启或授权，稍后自动连接';
        return;
      }
      if (_disposed || !_foreground || !_autoAllowed) return;
      state = '正在连接上次的大鹅…';
      notifyListeners();
      AppLog.write('BLE_AUTO_CONNECT_START');
      await connectRememberedDevice(_lastDeviceId!);
      _retryCount = 0;
      AppLog.write('BLE_AUTO_CONNECT_SUCCESS');
    } catch (exception) {
      _retryCount++;
      state = '大鹅暂时不在身边，稍后自动连接';
      AppLog.write('BLE_AUTO_CONNECT_RETRY type=${exception.runtimeType}');
    } finally {
      _connecting = false;
      busy = false;
      if (!_disposed) notifyListeners();
      // 未授权/蓝牙关闭时仅等状态变化或下次回前台，不反复请求权限。
      if (_retryCount > 0) _scheduleReconnect();
    }
  }

  /// 当前是否仍在一次语音流程中；终态不会重新开启录音，无异常。
  bool get voiceActive => const {
    'STARTING',
    'LISTENING',
    'THINKING',
    'PLAYING',
  }.contains(voiceState);

  /// 将设备真实状态译为温和提示；不把“请求已发送”当作“麦克风已就绪”。
  String get voiceMessage => switch (voiceState) {
    'STARTING' => '正在准备，等大鹅说“我在听”再开口',
    'LISTENING' => '我在听，问我“今天涂啥”吧',
    'THINKING' => '收音已结束，正在准备回答',
    'PLAYING' => '正在回答你 · 收音已关闭',
    'DONE' => '这次说完啦，收音已关闭',
    'NO_SPEECH' => '没听到说话，已结束；想说时再点一下',
    'UNRELATED' => '这次没听懂护肤问题，收音已关闭',
    'CANCELLED' => '这次已取消，收音已关闭',
    'TIMEOUT' => '这次等待太久，已结束，请再试一次',
    'ERROR' => '这次没完成，已结束，请检查 Mac 中转后重试',
    'DISCONNECTED' => '蓝牙已断开，设备会自动停止本次语音',
    _ => '点一下才收音，说完自动结束',
  };

  /// 语音命令的可替换传输入口；command为V协议，返回设备回执，失败抛异常。
  @visibleForTesting
  Future<List<String>> voiceRequest(String command) => _command(command);

  /// 接受完整语音回执；格式非法抛StateError，离线时不会虚构监听成功。
  void _applyVoice(List<String> reply) {
    if (reply.length != 4 ||
        reply[0] != 'VOICE' ||
        int.tryParse(reply[1]) == null ||
        !const {
          'IDLE',
          'STARTING',
          'LISTENING',
          'THINKING',
          'PLAYING',
          'DONE',
          'NO_SPEECH',
          'UNRELATED',
          'CANCELLED',
          'TIMEOUT',
          'ERROR',
        }.contains(reply[2]) ||
        !const {'0', '1'}.contains(reply[3])) {
      throw StateError('设备语音状态不兼容，请更新固件');
    }
    voiceId = int.parse(reply[1]);
    if (voiceState != reply[2]) {
      AppLog.write('VOICE_STATE id=$voiceId state=${reply[2]}');
    }
    voiceState = reply[2];
    voiceHostReady = reply[3] == '1';
    if (!voiceActive) _voiceStarted = null;
    if (!_disposed) notifyListeners();
  }

  /// 手机按钮开启单次语音；重复点击不另开录音，失败尽力取消，异常交给run处理。
  Future<void> startVoice() async {
    if (voiceActive) return;
    try {
      _applyVoice(await voiceRequest('V|start'));
      _voiceStarted = DateTime.now();
    } catch (_) {
      // 应答丢失也可能已经开始收音，因此补发取消，设备另有独立时限兜底。
      try {
        await voiceRequest('V|cancel');
      } catch (_) {
        /* 断线由设备自行停止。 */
      }
      rethrow;
    }
  }

  /// 取消本轮；点击取消、App退后台或主动断连时调用，失败抛异常，设备本身有超时兜底。
  Future<void> cancelVoice() async {
    if (!connected || !voiceActive) return;
    _applyVoice(await voiceRequest('V|cancel'));
  }

  /// 每秒回读真实状态；busy时让路给计划同步。无响应时主动取消，不无限显示“我在听”。
  Future<void> refreshVoice() async {
    if (!connected || busy || _voicePolling || _disposed) return;
    _voicePolling = true;
    try {
      _applyVoice(await voiceRequest('V|status'));
      if (_voiceStarted != null &&
          DateTime.now().difference(_voiceStarted!).inSeconds > 70) {
        await cancelVoice();
      }
    } catch (_) {
      if (voiceActive) {
        try {
          await voiceRequest('V|cancel');
        } catch (_) {
          /* 设备时限兜底。 */
        }
        voiceState = 'TIMEOUT';
        if (!_disposed) notifyListeners();
      }
      voiceHostReady = false;
    } finally {
      _voicePolling = false;
    }
  }

  /// 创建控制器，不执行平台调用；initialize 单独负责异步加载，无异常。
  GooseController();

  /// 读取草稿及上次设备；有设备记忆才安静恢复连接，首次安装不弹权限框，读取失败可见。
  Future<void> initialize() async {
    try {
      _prefs = await SharedPreferences.getInstance();
      _lastDeviceId = _prefs!.getString('last-goose-id-v1');
      final storedTodos = jsonDecode(_prefs!.getString('todos-v1') ?? '[]');
      if (storedTodos is List) {
        todos = storedTodos
            .whereType<Map>()
            .where(
              (v) =>
                  v['id'] is String && v['text'] is String && v['done'] is bool,
            )
            .map((v) => Map<String, dynamic>.from(v))
            .take(50)
            .toList();
      }
      todos = normalizeTodos(todos);
      todoState = todos.isEmpty ? '连上大鹅后自动同步' : '已保存在手机 · 连上后自动同步';
      final saved = _prefs!.getString('week-v1');
      if (saved != null) {
        final data = (jsonDecode(saved) as List)
            .map((day) => (day as List).cast<String>())
            .toList();
        encodePlan(data);
        plan = data;
        hasLocal = true;
      }
    } catch (exception, stack) {
      error = '手机草稿暂时没读出来，请稍后重试';
      AppLog.write('LOCAL_LOAD_ERROR $exception\n$stack');
    }
    ready = true;
    if (!_disposed) notifyListeners();
    _scheduleReconnect(Duration.zero);
  }

  /// 保存编辑结果至手机；按调用顺序串行，写入失败可见，避免快速编辑倒序覆盖。
  Future<void> saveLocal() async {
    final snapshot = jsonEncode(plan);
    final task = _localSave.then((_) async {
      _prefs ??= await SharedPreferences.getInstance();
      if (!await _prefs!.setString('week-v1', snapshot)) {
        throw StateError('手机草稿暂时没保存，请稍后重试');
      }
      hasLocal = true;
      AppLog.write('LOCAL_PLAN_SAVED');
    });
    _localSave = task.catchError((Object _) {
      error = '手机草稿暂时没保存，请稍后重试';
      notifyListeners();
    });
    await task;
    notifyListeners();
  }

  /// 执行一个用户操作并集中呈现异常；operation 为异步闭包，返回成功标记，不向外抛异常。
  Future<bool> run(Future<void> Function() operation) async {
    if (busy) {
      return false;
    }
    busy = true;
    error = '';
    notifyListeners();
    try {
      await operation();
      return true;
    } catch (e) {
      error = e is FormatException ? e.message : _friendlyError(e);
      AppLog.write('OPERATION_ERROR type=${e.runtimeType}');
      return false;
    } finally {
      busy = false;
      progress = '';
      notifyListeners();
    }
  }

  /// 将平台异常转换成可行动的中文提示；输入异常，返回说明，不包含计划内容。
  String _friendlyError(Object e) {
    if (e is TimeoutException) {
      return '设备应答超时，请靠近大鹅，重新连接后再试';
    }
    if (e is StateError) {
      return e.message.toString();
    }
    return '这一步暂时没完成，请检查蓝牙和权限后重试';
  }

  /// 请求当前平台需要的权限；Android ≤30需定位权限用于 BLE 扫描，不采集位置；拒绝时抛 StateError。
  Future<void> _permissions() async {
    if (!await FlutterBluePlus.isSupported) {
      throw StateError('这台手机不支持 BLE 蓝牙');
    }
    if (Platform.isAndroid) {
      final sdk =
          await const MethodChannel(
            'goose/platform',
          ).invokeMethod<int>('sdkInt') ??
          31;
      _legacyAndroid = sdk <= 30;
      final required = sdk >= 31
          ? [Permission.bluetoothScan, Permission.bluetoothConnect]
          : [Permission.locationWhenInUse];
      final result = await required.request();
      if (result.values.any((status) => !status.isGranted)) {
        throw StateError('请在系统设置中允许蓝牙/附近设备权限；旧安卓还需要定位权限');
      }
    } else if (Platform.isIOS &&
        !await Permission.bluetooth.request().isGranted) {
      throw StateError('请在系统设置中允许蓝牙权限');
    }
    _watchAdapter();
    final adapter = await FlutterBluePlus.adapterState
        .where((s) => s != BluetoothAdapterState.unknown)
        .first
        .timeout(const Duration(seconds: 6));
    if (adapter != BluetoothAdapterState.on) {
      throw StateError('请打开手机蓝牙，再寻找大鹅；旧安卓还需开启定位开关');
    }
  }

  /// 扫描声明自定义服务的大鹅，只列出匹配设备；扫描结束或失败总会停止底层扫描。
  Future<void> scan() async {
    _autoAllowed = false; // 手动选设备期间不抢着连接旧设备。
    _reconnectTimer?.cancel();
    await _permissions();
    devices = [];
    state = '正在寻找大鹅…';
    notifyListeners();
    await _scan?.cancel();
    _scan = FlutterBluePlus.onScanResults.listen(
      (results) {
        devices = results;
        notifyListeners();
      },
      onError: (Object _) {
        error = '扫描失败，请检查系统蓝牙和定位开关';
        notifyListeners();
      },
    );
    try {
      await FlutterBluePlus.startScan(
        withServices: [Guid(serviceUuid)],
        timeout: const Duration(seconds: 10),
        androidUsesFineLocation: _legacyAndroid,
      );
      await FlutterBluePlus.isScanning.where((value) => !value).first;
      state = devices.isEmpty ? '未找到大鹅，请确认设备已开机' : '选择你的大鹅';
    } finally {
      await FlutterBluePlus.stopScan();
      await _scan?.cancel();
      _scan = null;
      notifyListeners();
    }
    AppLog.write('BLE_SCAN_END count=${devices.length}');
  }

  /// 建立并验证服务、订阅应答、校时；首次安装时读取设备计划，失败释放连接并抛异常给 run。
  Future<void> connect(BluetoothDevice device) async {
    _autoAllowed = true;
    _reconnectTimer?.cancel();
    await disconnect(manually: false);
    state = '正在连接…';
    notifyListeners();
    _device = device;
    try {
      await device.connect(
        license: License.nonprofit,
        timeout: const Duration(seconds: 15),
        mtu: null,
      );
      if (_disposed) throw StateError('App已关闭');
      final services = await device.discoverServices();
      final service = services
          .where((s) => s.uuid == Guid(serviceUuid))
          .firstOrNull;
      if (service == null) {
        throw StateError('设备不是兼容的大鹅固件');
      }
      _rx = service.characteristics.where((c) => c.uuid == Guid(rxUuid)).first;
      final tx = service.characteristics
          .where((c) => c.uuid == Guid(txUuid))
          .first;
      _buffer = '';
      _notifications = tx.onValueReceived.listen(_onBytes);
      await tx.setNotifyValue(true);
      _connection = device.connectionState.listen((value) {
        if (!_disposed &&
            identical(_device, device) &&
            value == BluetoothConnectionState.disconnected) {
          _clearConnection('连接已断开，稍后自动重连');
          _scheduleReconnect();
        }
      });
      connected = true;
      final hello = await _command('H');
      _parseHello(hello);
      try {
        await readReminder();
      } catch (_) {
        AppLog.write("REMINDER_UNAVAILABLE");
      }
      final length = int.parse(hello[5]);
      if (!hasLocal && length > 0) {
        final bytes = await _readPlan(length);
        if (planHash(bytes) != remoteHash) {
          throw StateError('设备计划校验失败');
        }
        plan = decodePlan(bytes);
        try {
          await saveLocal();
        } catch (_) {
          // 手机存储和 BLE 是独立能力：保存失败要提示，但不能主动断开有效连接。
          error = '已连上大鹅，手机草稿还没保存，请稍后重试';
          AppLog.write('CONNECTED_LOCAL_SAVE_PENDING');
        }
      }
      await _command('T|${DateTime.now().millisecondsSinceEpoch ~/ 1000}');
      if (_disposed || !identical(_device, device) || !connected) {
        throw StateError('连接已结束');
      }
      await rememberDevice(device.remoteId.str);
      if (_disposed) throw StateError('App已关闭');
      _retryCount = 0;
      state = '已连接 · 时间已校准';
      AppLog.write('BLE_CONNECTED protocol=1');
      await refreshFocus();
      todoDirty = true;
      await _autoSyncTodos();
      unawaited(refreshWifi());
      int polls = 0;
      _voiceTimer = Timer.periodic(const Duration(seconds: 1), (_) {
        if (!_foreground) return;
        unawaited(refreshFocus());
        if (voiceActive || ++polls % 5 == 0) unawaited(refreshVoice());
        if (polls % 5 == 0) unawaited(_autoSyncTodos());
        if (polls % 5 == 0) unawaited(refreshWifi());
      });
      notifyListeners();
    } catch (_) {
      await disconnect(manually: false);
      rethrow;
    }
  }

  /// 解析版本握手；body 为 HELLO 后续字段，版本不兼容/字段不完整抛 StateError。
  void _parseHello(List<String> body) {
    if (body.length != 6 || body[0] != 'HELLO' || body[1] != '1') {
      throw StateError('设备协议版本不兼容，请更新固件');
    }
    battery = int.parse(body[2]);
    remoteHash = int.parse(body[4]);
  }

  /// 按换行组装分片应答，以请求编号投递；超长/无关消息丢弃，不执行任意设备文本。
  void _onBytes(List<int> bytes) {
    _buffer += ascii.decode(bytes, allowInvalid: true);
    if (_buffer.length > 4096) {
      _buffer = '';
      return;
    }
    while (_buffer.contains('\n')) {
      final at = _buffer.indexOf('\n');
      final line = _buffer.substring(0, at);
      _buffer = _buffer.substring(at + 1);
      final parts = line.split('|');
      if (parts.length < 4 || parts[0] != 'R') {
        continue;
      }
      final pending = _requests.remove(parts[1]);
      if (pending == null) {
        continue;
      }
      if (parts[2] == 'OK') {
        pending.complete(parts.sublist(3));
      } else {
        final message = switch (parts[3]) {
          'WIFI_BUSY' => '大鹅正在联网，请稍后再试',
          'WIFI_VALUE' => 'Wi-Fi 名称或密码格式不正确',
          'WIFI_MEMORY' => '大鹅暂时没有足够内存启动联网，其余功能可继续使用',
          'VOICE_HOST_OFFLINE' => '请把大鹅接到 Mac，并开启语音中转后再试',
          'CODEX_MAC_OFFLINE' => '请确认Macbook已开机，并且大鹅已连接Macbook同步服务',
          'CODEX_ACTIVE' => '正在运行、等你回答和待查看的对话不能撤下，请刷新状态',
          'CODEX_BUSY' => '上一项Codex操作还没结束，请稍后重试',
          'TODO_STORAGE' => '设备待办没有保存，手机内容已保留，请重试',
          'TODO_MEMORY' => '大鹅暂时忙，手机待办已保留，稍后重试',
          'TODO_INVALID' => '待办校验失败，手机内容已保留',
          'TODO_OFFSET' => '待办传输中断，稍后自动重试',
          'VOICE_BUSY' => '大鹅还在结束上一轮，请稍后再点',
          'VOICE_MEMORY' => '语音暂时没准备好，小院仍可使用',
          _ => '设备暂时没完成操作：${parts[3]}',
        };
        pending.completeError(StateError(message));
      }
    }
  }

  /// 带唯一编号发送 ASCII 命令，逐20字节有响应写入；返回业务回执，断线/超时抛异常。
  Future<List<String>> _command(String command) async {
    if (!connected || _rx == null) {
      throw StateError('请先连接大鹅');
    }
    final id = (++_id).toString();
    final split = command.split('|');
    final wire = ascii.encode(
      '${split.first}|$id${split.length > 1 ? '|${split.skip(1).join('|')}' : ''}\n',
    );
    final completer = Completer<List<String>>();
    _requests[id] = completer;
    // 立即挂接超时/异常处理，防止写入过程中断线造成未处理的异步异常。
    final response = completer.future.timeout(const Duration(seconds: 10));
    unawaited(
      response.then<void>((_) {}, onError: (Object _, StackTrace _) {}),
    );
    try {
      // 轮询与用户操作可并行等待回执，但完整命令的分片不能互相穿插。
      final rx = _rx!;
      final write = _writes.then((_) async {
        for (var i = 0; i < wire.length; i += 20) {
          if (!connected || _rx != rx) throw StateError('蓝牙连接已变化，请重试');
          await rx.write(
            wire.sublist(i, math.min(i + 20, wire.length)),
            withoutResponse: false,
          );
        }
      });
      _writes = write.catchError((Object _) {});
      await write;
      return await response;
    } finally {
      _requests.remove(id);
    }
  }

  /// 从设备分块回读整周数据；校验偏移与长度，任何不一致抛 StateError，避免误报同步成功。
  Future<List<int>> _readPlan(int length) async {
    if (length < 8 || length > 2066) {
      throw StateError('设备计划长度不合法');
    }
    final bytes = <int>[];
    while (bytes.length < length) {
      final reply = await _command('G|${bytes.length}');
      if (reply.length != 3 ||
          reply[0] != 'PLAN' ||
          int.parse(reply[1]) != bytes.length) {
        throw StateError('回读位置不一致，请重新同步');
      }
      final block = hexDecode(reply[2]);
      if (block.isEmpty || bytes.length + block.length > length) {
        throw StateError('回读长度不一致');
      }
      bytes.addAll(block);
    }
    return bytes;
  }

  /// 同步当前草稿快照并校时；设备完整保存且逐字节回读一致才返回，失败保留手机草稿。
  Future<void> sync() async {
    final bytes = encodePlan(plan);
    await saveLocal();
    await _command('T|${DateTime.now().millisecondsSinceEpoch ~/ 1000}');
    final hash = planHash(bytes);
    await _command('B|${bytes.length}|$hash');
    for (var i = 0; i < bytes.length; i += 80) {
      final end = math.min(i + 80, bytes.length);
      final reply = await _command('D|$i|${hexEncode(bytes.sublist(i, end))}');
      if (reply.length != 2 ||
          reply[0] != 'DATA' ||
          int.parse(reply[1]) != end) {
        throw StateError('设备接收位置不一致');
      }
      progress = '正在同步 ${(end * 100 / bytes.length).round()}%';
      notifyListeners();
    }
    final saved = await _command('C');
    if (saved.length != 2 ||
        saved[0] != 'SAVED' ||
        int.parse(saved[1]) != hash) {
      throw StateError('设备未确认保存');
    }
    progress = '正在回读核对…';
    notifyListeners();
    final readback = await _readPlan(bytes.length);
    if (!listEquals(bytes, readback)) {
      throw StateError('回读内容不一致，请重新同步');
    }
    remoteHash = hash;
    state = '已同步 · 手机断开也照常显示';
    AppLog.write('PLAN_SYNC_VERIFIED bytes=${bytes.length} hash=$hash');
    notifyListeners();
  }

  /// 发送固定动作名，设备回执后返回；参数为 wing/bow/walk/idle，失败抛异常。
  Future<void> action(String name) async {
    await _command('A|$name');
    AppLog.write('PET_ACTION $name');
  }

  /// 标记断线、释放待回执请求；不清除手机计划，无异常。
  void _clearConnection(String message) {
    _voiceTimer?.cancel();
    _voiceTimer = null;
    voiceState = voiceActive ? 'DISCONNECTED' : 'IDLE';
    voiceHostReady = false;
    _voiceStarted = null;
    connected = false;
    focusAvailable = false;
    _rx = null;
    state = message;
    _buffer = '';
    remoteHash = null;
    for (final pending in _requests.values) {
      if (!pending.isCompleted) {
        pending.completeError(StateError('蓝牙已断开，请重新连接'));
      }
    }
    _requests.clear();
    AppLog.write('BLE_DISCONNECTED');
    if (!_disposed) notifyListeners();
  }

  /// 释放连接；manually=true暂停本次打开期间的自动重连，下次打开仍记住设备，无异常。
  Future<void> disconnect({bool manually = true}) async {
    if (manually) {
      _autoAllowed = false;
      _reconnectTimer?.cancel();
      AppLog.write('BLE_AUTO_CONNECT_PAUSED_BY_USER');
    }
    try {
      await cancelVoice();
    } catch (_) {
      AppLog.write('VOICE_CANCEL_ON_DISCONNECT_PENDING');
    }
    await _notifications?.cancel();
    _notifications = null;
    await _connection?.cancel();
    _connection = null;
    final device = _device;
    _device = null;
    _clearConnection('未连接');
    try {
      await device?.disconnect();
    } catch (_) {
      AppLog.write('BLE_DISCONNECT_PLATFORM_ERROR');
    }
  }

  /// 判断当前草稿是否与本次连接读取/确认的设备哈希一致，非法草稿返回 false，无异常。
  bool get synced {
    try {
      return connected && remoteHash == planHash(encodePlan(plan));
    } catch (_) {
      return false;
    }
  }

  /// 页面销毁时释放订阅；平台异步清理由 future 独立完成，不在释放后通知 UI。
  @override
  void dispose() {
    _reminderTimer?.cancel();
    _disposed = true;
    _reconnectTimer?.cancel();
    _voiceTimer?.cancel();
    _adapter?.cancel();
    _scan?.cancel();
    _notifications?.cancel();
    _connection?.cancel();
    _device?.disconnect();
    super.dispose();
  }
}

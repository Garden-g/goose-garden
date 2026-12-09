import 'dart:async';

import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import 'goose_controller.dart';

const wifiShareChannel = MethodChannel('goose/wifi');

bool get supportsWifiShare =>
    !kIsWeb && defaultTargetPlatform == TargetPlatform.android;

class WifiCredentials {
  const WifiCredentials(this.ssid, this.password);

  final String ssid;
  final String password;

  /// 读取指定的系统二维码入口。取消或没有待处理图片时返回 null。
  static Future<WifiCredentials?> readImage(String method) async {
    final result = await wifiShareChannel.invokeMapMethod<String, String>(
      method,
    );
    if (result == null) return null;
    final ssid = result['ssid'] ?? '';
    final password = result['password'] ?? '';
    final type = result['type']?.toUpperCase();
    if (ssid.isEmpty) throw const FormatException('这张二维码没有 Wi-Fi 名称');
    if (type == 'NOPASS') return WifiCredentials(ssid, '');
    const personalWifi = {
      'WPA',
      'WPA2',
      'WPA3',
      'WPA/WPA2',
      'WPA2/WPA3',
      'SAE',
    };
    if (!personalWifi.contains(type)) {
      throw const FormatException('请使用家用 Wi-Fi 的分享二维码');
    }
    if (password.isEmpty) throw const FormatException('这张 Wi-Fi 二维码没有包含密码');
    return WifiCredentials(ssid, password);
  }
}

String wifiShareError(Object error) => switch (error) {
  FormatException(:final message) => message,
  PlatformException(code: 'no_wifi_qr') => '没有读到 Wi-Fi 二维码，请选择完整的分享截图',
  _ => '暂时打不开手机分享，可以手动填写 Wi-Fi',
};

/// 在用户确认后才把 Wi-Fi 配置交给蓝牙控制器。
class WifiSetupDialog extends StatefulWidget {
  const WifiSetupDialog({
    super.key,
    required this.controller,
    required this.sharedNetwork,
  });

  final GooseController controller;
  final ValueListenable<WifiCredentials?> sharedNetwork;

  @override
  State<WifiSetupDialog> createState() => _WifiSetupDialogState();
}

class _WifiSetupDialogState extends State<WifiSetupDialog> {
  final ssid = TextEditingController();
  final password = TextEditingController();
  bool manual = !supportsWifiShare,
      imported = false,
      busy = false,
      reveal = false;
  String? feedback;

  @override
  void initState() {
    super.initState();
    widget.sharedNetwork.addListener(onSharedNetwork);
    final initial = widget.sharedNetwork.value;
    if (initial != null) {
      fill(initial);
    } else if (supportsWifiShare) {
      unawaited(prefillName());
    }
  }

  @override
  void dispose() {
    widget.sharedNetwork.removeListener(onSharedNetwork);
    ssid.dispose();
    password.dispose();
    super.dispose();
  }

  Future<void> prefillName() async {
    try {
      final name = await wifiShareChannel.invokeMethod<String>('networkName');
      if (mounted && name != null && ssid.text.isEmpty) ssid.text = name;
    } on PlatformException {
      // The user can still use a QR or enter the name when Android withholds it.
    } on MissingPluginException {
      // Other builds may not provide the Android bridge.
    }
  }

  void fill(WifiCredentials network) {
    ssid.text = network.ssid;
    password.text = network.password;
    imported = true;
    manual = false;
    reveal = false;
    feedback = null;
  }

  void onSharedNetwork() {
    final network = widget.sharedNetwork.value;
    if (network != null) {
      FocusScope.of(context).unfocus();
      setState(() => fill(network));
    }
  }

  Future<void> openSettings() async {
    try {
      await wifiShareChannel.invokeMethod<void>('openSettings');
    } catch (error) {
      if (mounted) setState(() => feedback = wifiShareError(error));
    }
  }

  Future<void> pickImage() async {
    setState(() {
      busy = true;
      feedback = null;
    });
    try {
      final network = await WifiCredentials.readImage('pickImage');
      if (mounted && network != null) setState(() => fill(network));
    } catch (error) {
      if (mounted) setState(() => feedback = wifiShareError(error));
    } finally {
      if (mounted) setState(() => busy = false);
    }
  }

  @override
  Widget build(BuildContext context) => ListenableBuilder(
    listenable: widget.controller,
    builder: (context, _) {
      final ready =
          widget.controller.connected &&
          !widget.controller.busy &&
          !widget.controller.wifiWorking;
      return AlertDialog(
        title: Text(manual ? '手动填写 Wi-Fi' : '连接 Wi-Fi'),
        content: SingleChildScrollView(
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            mainAxisSize: MainAxisSize.min,
            children: [
              if (manual) ...[
                TextField(
                  controller: ssid,
                  keyboardType: TextInputType.text,
                  textInputAction: TextInputAction.next,
                  autocorrect: false,
                  smartDashesType: SmartDashesType.disabled,
                  smartQuotesType: SmartQuotesType.disabled,
                  decoration: const InputDecoration(labelText: 'Wi-Fi 名称'),
                ),
                const SizedBox(height: 12),
                TextField(
                  controller: password,
                  obscureText: !reveal,
                  autocorrect: false,
                  enableSuggestions: reveal,
                  smartDashesType: SmartDashesType.disabled,
                  smartQuotesType: SmartQuotesType.disabled,
                  decoration: InputDecoration(
                    labelText: 'Wi-Fi 密码',
                    helperText: '开放网络可留空',
                    suffixIcon: IconButton(
                      tooltip: reveal ? '隐藏密码' : '显示密码',
                      icon: Icon(
                        reveal ? Icons.visibility_off : Icons.visibility,
                      ),
                      onPressed: () => setState(() => reveal = !reveal),
                    ),
                  ),
                ),
              ] else if (imported) ...[
                Text('已读取 ${ssid.text}'),
                const SizedBox(height: 8),
                const Text('确认后把这份 Wi-Fi 配置发给大鹅。'),
              ] else ...[
                const Text('把手机的 Wi-Fi 分享码分享到「大鹅的小院」，就会自动填好。'),
                const SizedBox(height: 12),
                FilledButton.icon(
                  onPressed: busy ? null : openSettings,
                  icon: const Icon(Icons.wifi),
                  label: const Text('去共享手机的 Wi-Fi'),
                ),
              ],
              if (supportsWifiShare && !manual)
                ExpansionTile(
                  tilePadding: EdgeInsets.zero,
                  title: const Text('其他配网方式'),
                  children: [
                    TextButton(
                      onPressed: busy ? null : pickImage,
                      child: Text(imported ? '选择另一张二维码' : '从相册读取二维码'),
                    ),
                    TextButton(
                      onPressed: busy
                          ? null
                          : () => setState(() => manual = true),
                      child: const Text('手动填写'),
                    ),
                  ],
                ),
              if (supportsWifiShare && manual)
                TextButton(
                  onPressed: () => setState(() => manual = false),
                  child: const Text('改用二维码'),
                ),
              if (!widget.controller.connected) const Text('先在小院通过蓝牙连接大鹅。'),
              if (feedback != null)
                Text(
                  feedback!,
                  style: TextStyle(color: Theme.of(context).colorScheme.error),
                ),
            ],
          ),
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(context),
            child: const Text('取消'),
          ),
          if (manual || imported)
            FilledButton(
              onPressed: ready && !busy
                  ? () => Navigator.pop(
                      context,
                      WifiCredentials(ssid.text, password.text),
                    )
                  : null,
              child: const Text('连接并测试'),
            ),
        ],
      );
    },
  );
}

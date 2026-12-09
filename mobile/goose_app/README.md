# 大鹅的小院

Flutter 手机 App，手机 BLE 直连 ESP32-S3；无服务器、无账号。

- 小院：连接设备、实际日期、今日护肤草稿、估算电量。
- 跟它说话：App通过BLE触发板载麦克风单次收音，说完关闭，可取消；首版需USB连接Mac，并运行根目录`scripts/goose_voice.py --serve --volume 90`。App不申请手机麦克风权限。
- 计划：七日编辑/增删/排序，手机本地保存，一键同步并校时。
- 逗鹅：拍翅膀、低头、溜达、休息；设备动作约8秒后恢复自动模式。
- 大鹅联网：在逗鹅页选择「连接 Wi-Fi」或「更换 Wi-Fi」。安卓可把系统 Wi-Fi 二维码截图分享到「大鹅的小院」，自动带入网络名和密码。相册导入和手填位于「其他配网方式」。大鹅保存配网并在开机后重连，App 本地不保存 Wi-Fi 密码。
- 每晚0–6步，每步1–16字符（最多48字节）。设备屏幕字库有限，过长名称会截断显示。
- 设备按中国时间 UTC+8 切换日期。同步会做完整校验、设备持久化确认和逐字节回读。

## 本地构建

工作区 `.tools/flutter`、`.tools/android-sdk`、`.tools/jdk` 为本机工具链。根目录 `logs/flutter-*.log` 保存构建与验证结果。

```sh
# 在本目录运行；只在直连 pub.dev 不通时使用镜像。
PUB_HOSTED_URL=https://pub.flutter-io.cn ../../.tools/flutter/bin/flutter pub get
../../.tools/flutter/bin/flutter analyze
../../.tools/flutter/bin/flutter test
../../.tools/flutter/bin/flutter build apk --release
```

安卓发布签名来自 `android/key.properties`，该文件已忽略，不要提交；私钥在根目录 `.tools/goose-release.jks`。更换电脑需保留私钥才能原包升级。FlutterBluePlus 依其许可仅按本项目个人非营利用途使用。

App运行日志为应用私有目录 `goose-app.log`，不记录护肤名称、其他设备扫描详情。手机未连接时可编辑草稿；连接失败/超时不声称同步成功。

安卓安装与蓝牙必须用真实手机验收；电脑 BLE、单元测试和 APK 构建通过均不能替代这一项。iOS 只保留工程及 BLE 兼容代码，尚未构建、签名或实测。

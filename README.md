# 大鹅花园

基于 Waveshare ESP32-S3-RLCD-4.2 的桌宠。Mac 通过蓝牙向板子同步 Codex 聊天状态，Loong 通过 HTTPS 推送短消息。手机应用负责配网和日常操作。

## 给 Dot 的 Loong 推送说明

[打开最新版 LOONG_PROMPT.md](LOONG_PROMPT.md)。其中包含发送地址、测试消息和板端回执的检查方法。2026-12-08 起使用项目的 Cloudflare Pages 域名，沿用 Loong 安全配置中的 `ESP32_PET_PUBLISH_TOKEN`。

## 2026-12-09 的 Codex 同步修复

Codex 的 SQLite 历史可能落后于当前聊天日志。同步现在以更新的生命周期事件为准，同一轮同一秒以内仍以 SQLite 的结束状态为准。修复后，最新结果从「待查看」进入「待跟进」，板子已通过蓝牙确认接收。

## 项目目录

| 路径 | 内容 |
|---|---|
| [firmware/goose_garden](firmware/goose_garden) | ESP32-S3 固件、显示、蓝牙与 Wi-Fi |
| [scripts](scripts) | Mac 端 Codex 同步桥接和本地开发工具 |
| [cloud/esp32_pet](cloud/esp32_pet) | Loong HTTP 服务与 Cloudflare Pages 转发 |
| [mobile/goose_app](mobile/goose_app) | Flutter 手机应用 |
| [design](design) | 界面预览和共用素材 |
| [tests](tests) | 同步、消息和设备协议测试 |

## 本地验证

同步和语音测试需要 Python 3.11、系统 C++ 编译器及 `pyserial`、`websockets`。连接板子时在 Mac 上安装 `bleak`。

```sh
python3 -m unittest discover -s tests -p 'test_goose*.py'
python3 -m unittest discover -s tests -p 'test_loong_service.py'
```

固件使用 Arduino CLI 和 Arduino-ESP32 3.3.12。将 [Waveshare 板卡资料](https://github.com/waveshareteam/ESP32-S3-RLCD-4.2/tree/d8bf7813d3b53251577ff03c03596ad6ad3acae0) 的 `examples/arduino/libraries` 提供给 Arduino CLI 的 `--libraries` 参数，编译目标为 `firmware/goose_garden`，板卡参数见 [upload_goose.py](scripts/upload_goose.py)。

Mac 桥接入口为 `scripts/goose_preview.py`。首次运行需使用本机启用时间（Unix 秒）创建 `build/goose-waiting-since.json`，格式为 `{"since": 启用时间}`。设备连接参数由本机提供，详见 `--help`。密钥、设备运行状态和本机日志保存在各自的本地配置目录。

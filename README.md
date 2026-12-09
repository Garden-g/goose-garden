# 大鹅花园

基于 Waveshare ESP32-S3-RLCD-4.2 的桌宠。Mac 通过蓝牙向板子同步 Codex 聊天状态，Dot 通过 HTTPS 推送短消息。手机应用负责配网和日常操作。

## Dot 推送说明

[查看 Dot 推送配置](LOONG_PROMPT.md)。其中包含发送地址、测试消息和板端回执的检查方法。2026-12-08 起使用项目的 Cloudflare Pages 域名，沿用 Dot 安全配置中的 `ESP32_PET_PUBLISH_TOKEN`。

## Codex 聊天状态如何同步

1. Codex 的 `UserPromptSubmit`、`PostToolUse`、`PermissionRequest`、`Stop` 和 `Interrupt` 钩子直接把状态发给 Mac 上的本地服务。`Stop` 标记本轮完成，`Interrupt` 标记本轮被打断。
2. 服务结合桌面聊天标题和当前未读标记更新列表。钩子只发送状态、会话 ID、轮次和时间。聊天日志和历史轮次数据库不参与同步。服务临时不可用时，钩子保存最新状态，供服务恢复后接收。
3. 列表有变化时立即通过蓝牙发送，板子收到后会回执。空闲时保留五秒心跳。

## 项目目录

| 路径 | 内容 |
|---|---|
| [firmware/goose_garden](firmware/goose_garden) | ESP32-S3 固件、显示、蓝牙与 Wi-Fi |
| [scripts](scripts) | Mac 端 Codex 同步桥接和本地开发工具 |
| [cloud/esp32_pet](cloud/esp32_pet) | Dot 推送服务与 Cloudflare Pages 转发 |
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

Mac 桥接入口为 `scripts/goose_preview.py`。在 Codex 用户钩子里配置上述事件运行 `scripts/goose_codex_hooks.py` 的绝对路径。需要在桌宠上显示同步提问时，可给 `request_user_input` 增加 `PreToolUse` 钩子。设备连接参数见 `--help`。

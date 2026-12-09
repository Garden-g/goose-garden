# 大鹅花园

基于 Waveshare ESP32-S3-RLCD-4.2 的桌宠。Mac 通过蓝牙向板子同步 Codex 聊天状态，Dot 通过 HTTPS 推送短消息。手机应用负责配网和日常操作。

## Dot 推送说明

[查看 Dot 推送配置](LOONG_PROMPT.md)。其中包含发送地址、测试消息和板端回执的检查方法。2026-12-08 起使用项目的 Cloudflare Pages 域名，沿用 Dot 安全配置中的 `ESP32_PET_PUBLISH_TOKEN`。

## Codex 聊天状态如何同步

1. Codex 钩子在收到用户消息、工具调用结束、请求权限和中断时，把事件写入本地。Mac 上的常驻服务每两秒读取一次。
2. 服务结合钩子事件、Codex 的聊天日志和桌面未读状态判断该显示什么。任务结束以 Codex 写下的完成记录为准。服务也会从 Codex 的 SQLite 历史补读状态，按时间采用较新的记录。
3. 服务通过蓝牙把列表发给板子，通常每五秒同步一次。板子收到后会回执。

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

Mac 桥接入口为 `scripts/goose_preview.py`。首次运行需使用本机启用时间（Unix 秒）创建 `build/goose-waiting-since.json`，格式为 `{"since": 启用时间}`。设备连接参数由本机提供，详见 `--help`。密钥、设备运行状态和本机日志保存在各自的本地配置目录。

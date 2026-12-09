# 给 Dot 的 Loong 桌宠推送说明

你运行在云端，请通过下面的公网HTTPS接口向我的ESP32 Pet桌宠发送短提示；无需访问我的Macbook或本地文件。

原 `esp32-pet.cooloong.asia` 已关闭。更新以后发送消息和查回执使用的地址，沿用安全配置中的发布凭证。

我会在你的云端安全配置中提供专用凭证ESP32_PET_PUBLISH_TOKEN。读取这项凭证作为Bearer token，不要打印或放进URL；如果未配置，只告诉我需要补这个字段，不要使用其他API Key或猜测凭证。

## 先测试一条

请求：POST https://racknerd-esp32-pet-garden.pages.dev/api/loong/message

请求头：
- Authorization: Bearer <ESP32_PET_PUBLISH_TOKEN的实际值>
- Content-Type: application/json

JSON正文：
```json
{"id":"loong-pages-resume-20261208","title":"Loong 测试","text":"桌宠的消息通道已换地址。","ttl_seconds":600}
```

收到ok:true、stored:true只代表云端保存成功，不能宣称板子已显示。

随后请求GET https://racknerd-esp32-pet-garden.pages.dev/api/loong/status，使用相同Authorization头；每隔15秒查询一次，最多4次。只有message.id为loong-pages-resume-20261208且message.displayed为true，才能告诉我实机已显示。超时就如实报告云端已保存、设备显示尚未确认，停止查询，不要重发新id。

## 后续规则

- 标题1～12字符，正文1～56字符，纯文本，无换行和控制字符；常见中文、英文、数字优先，先不用emoji。
- id为1～64位英文字母、数字、连字符或下划线。每个新提示用新id；同一次发送失败重试，必须复用相同id和完整正文。
- 相同id/相同内容返回duplicate:true，不增加消息、不延长有效期；同id改内容会被拒绝，最近256条保留幂等记录。
- 消息一直保留，直到下一条消息替换；无需定时重发保活。ttl_seconds仅兼容旧请求（60～86400秒），不再使消息过期，expires_at返回null、retention为until_replaced。
- 板子正常每15秒领取一次，网络故障会退避，专注全屏时不显示提示，因此回执可能延迟。
- 这枚凭证只允许发短提示和查回执，不能控制设备或修改待办。
- 暂时只测试这一条，不建立定时任务、不批量发送、不生成语音。测试完等我安排后续每日内容。

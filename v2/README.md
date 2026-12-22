# V2：企业微信群机器人推送版

目标：不操作微信 PC 窗口，不依赖鼠标键盘和 GUI 截图；定时生成每日读经图片后，通过企业微信群机器人 Webhook 发送。

## 目录原则

- `v1/`：保留现有 Windows 微信 GUI 自动化方案，独立维护。
- `v2/`：只维护无 GUI 的企业微信 / API 方案，独立维护。
- 两个版本不共享代码，避免 V1 的窗口坐标、调试浮层和微信自动化逻辑影响 V2。

## 当前能力

已实现企业微信群机器人：

- 发送文字消息；
- 发送本地图片消息；
- `run_v2.py` 作为 V2 编排入口，可直接发送已有图片；
- 配置从 `v2/.env` 读取，不把 Webhook 地址写进代码。

尚未接入：

- V2 自己的图片生成脚本；
- Windows 任务计划程序定时运行；
- 发送结果日志告警和失败重试。

## 配置步骤

1. 在企业微信目标群里添加「群机器人」。
2. 复制机器人 Webhook 地址。
3. 在 `v2/` 下复制 `.env.example` 为 `.env`。
4. 填入：

```env
WECOM_WEBHOOK_URL=https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=你的key
```

5. 保存后先测试文字消息：

```powershell
cd C:\Users\zws\Doubao\projects\daily-bible-image\v2
python wecom_sender.py --text "V2 测试消息"
```

6. 再测试图片：

```powershell
python run_v2.py --image output\你的图片.png --text "今日读经图片"
```

## 说明

- 群机器人只能发到它所在的企业微信群，不能直接操作个人微信。
- 图片发到企业微信群后，你可以在企业微信里手动转发到个人微信或个人微信群。
- 企业微信机器人图片消息有大小和格式限制；如果后续图片过大，需要先压缩或改用自建应用媒体上传。

## 安全要求

- 不要把 Webhook URL 写进代码或提交到 Git。
- 凭证统一放在 `v2/.env`，并确保 `.env` 已被 `.gitignore` 忽略。
- 先发送测试消息和测试图片，确认成功后再接入每日定时任务。

## 后续文件

- `run_v2.py`：V2 编排入口，当前支持发送已有图片。
- `wecom_sender.py`：企业微信群机器人文字和图片发送。
- `daily_bible.py`：下一步从 V1 复制或重写的 V2 图片生成代码。
- `.env.example`：配置样例，不含真实密钥。

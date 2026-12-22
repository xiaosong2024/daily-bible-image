> 两个分支的启动脚本统一命名为 `run_daily.py`；在 `v2` 分支中，它是企业微信推送版本入口。

# V2：企业微信群机器人推送版

目标：不操作微信 PC 窗口，不依赖鼠标键盘和 GUI 截图；由 V2 自己生成每日读经图片，再通过企业微信群机器人 Webhook 发送。

## 分支原则

- `v1` 分支：保留 Windows 微信 GUI 自动化方案，根目录只放 V1 文件。
- `v2` 分支：只维护无 GUI 的企业微信 / API 方案，根目录只放 V2 文件。
- V1 和 V2 不共享代码，不互相导入或调用；V2 的图片生成、输出、日志和发送都在当前分支根目录内管理。

## 当前能力

V2 已实现：

- `daily_bible.py`：V2 独立的读经内容抓取、正文清洗、图片排版和图片生成。
- `wecom_sender.py`：通过企业微信群机器人发送文字消息和本地图片消息。
- `app_message_sender.py`：通过企业微信自建应用消息发给指定企业成员。
- `group_msg_sender.py`：通过客户联系企业群发创建任务，成员在企业微信手机端确认后发给客户单聊或客户群。
- `run_daily.py`：V2 编排入口，支持生成图片、只生成不发送、群机器人发送、应用消息发送、企业群发，以及直接发送已有图片。
- 配置从根目录 `.env` 读取，不把 Webhook、Secret 等敏感信息写进代码。
- 图片和文本输出到 `output/`，日志写入 `logs/`。

尚未接入：

- Windows 任务计划程序定时运行；
- 发送失败自动重试；
- 失败告警；
- 应用消息长图自动切片发送。

## 文件说明

| 文件 | 作用 |
|---|---|
| `run_daily.py` | V2 总入口，负责编排图片生成和企业微信发送 |
| `daily_bible.py` | V2 独立图片生成模块，负责抓取、清洗、排版和保存图片 |
| `wecom_sender.py` | 企业微信群机器人文字/图片发送模块 |
| `app_message_sender.py` | 企业微信自建应用消息模块，发给指定成员 |
| `group_msg_sender.py` | 客户联系企业群发模块，创建待成员确认的群发任务 |
| `.env.example` | 环境变量模板，不含真实密钥 |
| `.env` | 本地真实配置，不应提交到 Git |
| `output/` | V2 生成的图片和文本 |
| `logs/` | V2 运行日志 |

## 配置步骤

1. 在企业微信目标群里添加「群机器人」。
2. 复制机器人 Webhook 地址。
3. 在当前 `v2` 分支根目录复制 `.env.example` 为 `.env`。
4. 填入：

```env
WECOM_WEBHOOK_URL=https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=你的key
```

5. 保存后先测试文字消息：

```powershell
cd C:\Users\zws\Doubao\projects\daily-bible-image
python wecom_sender.py --text "V2 测试消息"
```

6. 再测试直接发送已有图片：

```powershell
python run_daily.py --image output\你的图片.png --text "今日读经图片"
```

## 生成并发送

### 默认运行：自动生成图片，但不发送

```powershell
python run_daily.py
```

指定日期生成：

```powershell
python run_daily.py --date 2026-12-22
```

### 生成图片并发送到群机器人

```powershell
python run_daily.py --send
```

指定日期并发送：

```powershell
python run_daily.py --date 2026-12-22 --send
```

不传 `--date` 时，`daily_bible.py` 默认生成明天的读经图片。

### 生成图片并发送到企业微信自建应用

先在企业微信管理后台创建或打开自建应用，确认应用可见范围包含你本人，然后在根目录 `.env` 填写：

```env
WECOM_CORPID=你的企业ID
WECOM_CORPSECRET=你的应用Secret
WECOM_AGENTID=你的应用AgentId
WECOM_TOUSER=你的企业成员userid
```

运行：

```powershell
python run_daily.py --send --app
```

也可以直接发送已有图片：

```powershell
python run_daily.py --image output\bible_xxx.png --text "今日读经图片" --send --app
```

应用消息会先发送到企业微信成员账号。若个人微信已关注「微信插件」并开启接收应用消息，可在个人微信的微信插件会话中查看提醒；图片是否能在微信插件中直接展示、保存或转发，需要以实际客户端表现为准。

### 创建客户联系企业群发任务

这个方案不是直接发送，而是先创建群发任务；成员需要在企业微信手机端确认后，图片才会发给外部客户单聊或客户群。

先在企业微信管理后台确认：

1. 已开通「客户联系」。
2. 当前自建应用已配置到「客户联系 → 可调用应用」。
3. 成员 `ZhangWeiSong` 在应用可见范围和客户联系使用范围内。
4. 已有至少一个微信客户，或已有配置过客户群管理的外部客户群。

在根目录 `.env` 填写：

```env
WECOM_CONTACT_SECRET=客户联系Secret
WECOM_GROUP_SENDER=ZhangWeiSong
WECOM_GROUP_CHAT_IDS=客户群chat_id
WECOM_EXTERNAL_USERIDS=客户external_userid
```

客户单聊群发：

```powershell
python run_daily.py --send --group
```

客户群群发：

```powershell
python run_daily.py --send --group --group-chat
```

也可以直接发送已有图片：

```powershell
python run_daily.py --image output\bible_xxx.png --text "今日读经图片" --send --group
```

先查看应用可见范围内的客户群：

```powershell
python group_msg_sender.py --list-groups
```

创建成功后，打开企业微信手机端的「群发助手」，找到待发送任务并确认。接口返回 `msgid` 只代表任务创建成功，不代表客户已经收到。

### 直接发送已有图片

```powershell
python run_daily.py --image output\bible_xxx.png --text "今日读经图片"
```

### 只发送文字

```powershell
python run_daily.py --text "V2 测试消息"
```

## 说明

- 群机器人只能发到它所在的企业微信群，不能直接操作个人微信，也不能保证发到含微信用户的外部群。
- 自建应用消息的接收对象是企业微信成员 `userid`，不是个人微信账号；它不能自动转发到个人微信好友或外部群。
- 应用消息可通过企业微信「微信插件」同步到个人微信的企业微信插件会话，但是否能直接显示图片、保存或转发，需要真机验证。
- 企业群发的接收方必须是已添加的外部客户或客户群；它不能直接发到个人微信文件传输助手，且需要成员在企业微信手机端确认。
- 图片发到企业微信后，可以在企业微信里手动转发到个人微信或个人微信群。
- 群机器人、应用消息和企业群发临时素材图片都有 2MB 限制；群机器人已支持压缩和切片，应用消息与企业群发会复用 V2 内部压缩逻辑，但不自动切片。
- V2 当前图片生成逻辑依赖 Windows 中文字体 `C:\Windows\Fonts\msyh.ttc`；后续迁移到 Linux 时需要替换为系统可用中文字体。

## 安全要求

- 不要把 Webhook URL 写进代码或提交到 Git。
- 凭证统一放在根目录 `.env`，并确保 `.env` 已被 `.gitignore` 忽略。
- 先发送测试消息和测试图片，确认成功后再接入每日定时任务。

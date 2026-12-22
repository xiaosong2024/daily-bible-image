# V1：微信 GUI 自动化版

当前分支是 `v1`。这个分支只保留 V1 的 Windows 电脑版微信 GUI 自动化方案，文件直接放在仓库根目录，不再使用 `v1/` 子目录。

## 目录结构

```text
daily-bible-image/
├── run_daily.py            # V1 主入口，编排图片生成和微信发送
├── daily_bible.py          # 读经内容抓取、清洗、排版和图片生成
├── wechat_sender.py        # 电脑版微信 GUI 自动化发送
├── debug_paragraphs.py     # 段落解析调试脚本
├── tasks.md                # V1 进度、卡点和待办记录
├── _legacy_morning_brief/  # 开机工作提醒旧版脚本
├── output/                 # 生成的图片和文本（本地运行产物）
├── logs/                  # 运行日志（本地运行产物）
└── screenshots/           # 调试截图（本地运行产物）
```

## 运行方式

在仓库根目录打开 PowerShell 或 CMD：

```powershell
python run_daily.py
```

默认是安全模式：生成图片，并把图片放入微信输入框，但不真实点击发送。

确认预览无误后真实发送：

```powershell
python run_daily.py --send
```

关闭调试浮层和慢速移动：

```powershell
python run_daily.py --send --no-debug
```

指定日期生成并发送：

```powershell
python run_daily.py --date 2026-12-22 --send
```

跳过生成，直接发送已有图片：

```powershell
python run_daily.py --skip-generate --image output\bible_xxx.png --send
```

## 工作流程

```text
定时任务或手动运行
  → run_daily.py 调用 daily_bible.py 生成图片
  → 解析生成图片路径
  → run_daily.py 调用 wechat_sender.py
  → 打开/激活电脑版微信
  → 找到目标群聊
  → 选择图片并放入输入框
  → dry-run 停在预览；加 --send 后点击发送
  → 写入 logs/ 和 screenshots/
```

## 注意事项

- V1 依赖 Windows 桌面会话、电脑版微信保持登录，以及微信窗口和分辨率稳定。
- 锁屏、远程桌面断开、微信版本更新、窗口位置变化都可能影响自动化。
- 普通个人微信群没有官方自动发图 API；本方案是模拟鼠标、键盘和剪贴板操作。
- 不要把 `output/`、`logs/`、`screenshots/`、`.env`、`__pycache__/` 等本地运行产物提交到 Git。
- V2 的企业微信 API 方案在 `v2` 分支维护；两个分支不共享代码，也不互相导入。

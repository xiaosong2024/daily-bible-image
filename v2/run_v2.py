# -*- coding: utf-8 -*-
"""
V2 每日读经编排入口。

当前阶段：
- 已支持直接发送已有图片；
- 后续把 V2 自己的 daily_bible.py 生成逻辑接进来后，可自动生成图片再发送。

常用命令：
    python run_v2.py --image output\\bible.png
    python run_v2.py --image output\\bible.png --text "今日读经图片"
    python run_v2.py --text "测试消息"
"""

import argparse
import datetime
import os
import subprocess
import sys
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent
LOG_DIR = ROOT / "logs"
LOG_DIR.mkdir(exist_ok=True)
ORCH_LOG = LOG_DIR / "run_v2.log"
SENDER = ROOT / "wecom_sender.py"


def log(message):
    line = f"[{datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] {message}"
    try:
        print(line, flush=True)
    except Exception:
        pass
    with ORCH_LOG.open("a", encoding="utf-8") as f:
        f.write(line + "\n")


def run_sender(image=None, text=None, skip_text=False):
    cmd = [sys.executable, str(SENDER)]
    if image:
        cmd += ["--image", str(image)]
    if text:
        cmd += ["--text", text]
    if skip_text:
        cmd.append("--skip-text")

    log("执行发送命令: " + " ".join(cmd))
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    p = subprocess.run(
        cmd,
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
    )
    if p.stdout:
        for line in p.stdout.splitlines():
            log("  [sender] " + line)
    if p.stderr:
        for line in p.stderr.splitlines():
            log("  [stderr] " + line)
    log(f"发送脚本退出码: {p.returncode}")
    return p.returncode


def main():
    parser = argparse.ArgumentParser(description="V2 每日读经企业微信推送")
    parser.add_argument("--image", help="直接发送指定图片；当前版本不自动生成")
    parser.add_argument("--text", default="", help="图片附带文字，或单独发送文字")
    parser.add_argument("--skip-text", action="store_true", help="有图片时不发送文字")
    args = parser.parse_args()

    if not args.image and not args.text:
        parser.error("当前版本至少提供 --image 或 --text；自动生成将在下一阶段接入。")

    image_path = None
    if args.image:
        image_path = Path(args.image)
        if not image_path.is_absolute():
            image_path = ROOT / image_path
        if not image_path.is_file():
            log(f"图片不存在: {image_path}")
            return 2

    return run_sender(image_path, args.text, args.skip_text)


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception:
        log("V2 编排异常:\n" + traceback.format_exc())
        raise

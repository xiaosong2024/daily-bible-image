# -*- coding: utf-8 -*-
"""
V2 企业微信群机器人发送模块。

当前优先支持：
- 企业微信群机器人 Webhook 发送图片；
- 可选发送一段文字说明。

配置文件：v2/.env
    WECOM_WEBHOOK_URL=https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=xxx

命令示例：
    python wecom_sender.py --image output\\bible.png
    python wecom_sender.py --image output\\bible.png --text "今日读经图片"
    python wecom_sender.py --text "测试消息"
"""

import argparse
import base64
import hashlib
import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def load_env():
    """读取 v2/.env；不覆盖系统环境变量。"""
    env_path = ROOT / ".env"
    if not env_path.exists():
        return
    for raw in env_path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip())


def get_webhook_url():
    load_env()
    return os.environ.get("WECOM_WEBHOOK_URL", "").strip()


def post_json(url, payload, timeout=30):
    """用标准库发送 JSON，避免依赖 requests。"""
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        headers={"Content-Type": "application/json; charset=utf-8"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"HTTP {e.code}: {detail}") from e
    except urllib.error.URLError as e:
        raise RuntimeError(f"网络请求失败: {e.reason}") from e

    try:
        return json.loads(body)
    except json.JSONDecodeError as e:
        raise RuntimeError(f"企业微信返回非 JSON: {body}") from e


def send_text(webhook_url, content):
    """发送群机器人文本消息。"""
    content = (content or "").strip()
    if not content:
        raise ValueError("文本内容不能为空")
    payload = {"msgtype": "text", "text": {"content": content}}
    result = post_json(webhook_url, payload)
    if result.get("errcode") != 0:
        raise RuntimeError(f"文本发送失败: {result}")
    return result


def send_image(webhook_url, image_path):
    """发送群机器人图片消息。

    企业微信机器人图片消息要求：
    - base64：图片内容 Base64；
    - md5：图片原始二进制的 MD5。
    图片大小限制以企业微信官方当前文档为准；常见限制为 2MB 以内。
    """
    image_path = Path(image_path)
    if not image_path.is_file():
        raise FileNotFoundError(f"图片不存在: {image_path}")

    raw = image_path.read_bytes()
    if not raw:
        raise ValueError(f"图片文件为空: {image_path}")

    md5 = hashlib.md5(raw).hexdigest()
    b64 = base64.b64encode(raw).decode("ascii")
    payload = {
        "msgtype": "image",
        "image": {"base64": b64, "md5": md5},
    }
    result = post_json(webhook_url, payload)
    if result.get("errcode") != 0:
        raise RuntimeError(f"图片发送失败: {result}")
    return result


def resolve_image_path(image_arg):
    """支持绝对路径和相对于 v2 目录的路径。"""
    p = Path(image_arg)
    if not p.is_absolute():
        p = ROOT / p
    return p.resolve()


def main():
    parser = argparse.ArgumentParser(description="V2 企业微信群机器人发送")
    parser.add_argument("--image", help="要发送的图片路径，例如 output/bible.png")
    parser.add_argument("--text", help="可选：发送图片前/单独发送的文字说明")
    parser.add_argument("--skip-text", action="store_true", help="有图片时不发送文字")
    args = parser.parse_args()

    webhook_url = get_webhook_url()
    if not webhook_url:
        print("未配置 WECOM_WEBHOOK_URL。请复制 .env.example 为 .env 并填写群机器人地址。")
        return 2

    if not args.image and not args.text:
        parser.error("至少提供 --image 或 --text")

    try:
        if args.text and not args.skip_text:
            print("发送文字消息...")
            send_text(webhook_url, args.text)
            time.sleep(0.5)

        if args.image:
            image_path = resolve_image_path(args.image)
            print(f"发送图片: {image_path}")
            send_image(webhook_url, image_path)
            print("图片发送成功。")
        else:
            print("文字消息发送成功。")
        return 0
    except Exception as e:
        print(f"发送失败: {e}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

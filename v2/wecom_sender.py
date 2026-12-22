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
import io
import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from PIL import Image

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


def _open_rgb_image(image_path):
    """打开图片并统一转换为 RGB，方便 JPEG 压缩和切片。"""
    try:
        img = Image.open(image_path)
        img.load()
    except Exception as exc:
        raise ValueError(f"无法读取图片: {image_path}") from exc

    # JPEG 不支持透明通道；灰度图也统一成 RGB，减少分支。
    if img.mode != "RGB":
        img = img.convert("RGB")
    return img


def _encode_jpeg(img, quality):
    """把 PIL 图片编码为 JPEG 字节。"""
    buffer = io.BytesIO()
    img.save(buffer, format="JPEG", quality=quality, optimize=True)
    return buffer.getvalue()


def prepare_image_bytes(image_path, max_bytes=2 * 1024 * 1024):
    """
    读取图片，并在超过企业微信限制时自动压缩。

    企业微信群机器人图片消息要求 Base64 编码前的原图不超过 2MB，
    支持 JPG/PNG。对于超长读经长图，直接发送 PNG 很容易超过限制。

    处理策略：
    1. 原图不超过限制时直接使用原始字节，避免无谓重编码；
    2. 超过限制时转为 RGB JPEG；
    3. 先降低 JPEG 质量，再逐步缩小宽度；
    4. 最终仍超过限制则抛出明确错误，由上层决定是否切片。

    返回：(图片二进制, 实际格式说明)
    """
    image_path = Path(image_path)
    if not image_path.is_file():
        raise FileNotFoundError(f"图片不存在: {image_path}")

    raw = image_path.read_bytes()
    if not raw:
        raise ValueError(f"图片文件为空: {image_path}")

    print(f"检查图片: {image_path.name}, 原始大小={len(raw)} bytes")

    # 未超过 2MB，直接返回原图。
    if len(raw) <= max_bytes:
        return raw, "original"

    img = _open_rgb_image(image_path)
    original_width, original_height = img.size
    print(f"图片尺寸: {original_width}x{original_height}，开始压缩")

    # 先尝试不同质量；如果仍超限，再缩小宽度。
    for scale in (1.0, 0.9, 0.8, 0.7, 0.6, 0.5, 0.4):
        current_width = max(1, int(original_width * scale))
        current_height = max(1, int(original_height * scale))
        resized = img
        if current_width != original_width:
            resized = img.resize((current_width, current_height), Image.Resampling.LANCZOS)

        for quality in (92, 85, 78, 70, 60, 50, 40):
            compressed = _encode_jpeg(resized, quality)
            if len(compressed) <= max_bytes:
                print(
                    f"图片已压缩: {len(raw)} -> {len(compressed)} bytes, "
                    f"size={current_width}x{current_height}, quality={quality}"
                )
                return compressed, f"JPEG q{quality} {current_width}x{current_height}"

    raise ValueError(
        f"图片压缩后仍超过 {max_bytes // 1024 // 1024}MB: {image_path}。"
        "需要按高度切片后逐张发送。"
    )


def split_long_image(image_path, max_bytes=2 * 1024 * 1024):
    """
    把超长图片按高度切成多张，每张压缩到企业微信限制内。

    切片策略：
    - 先按目标高度从下往上切；
    - 每片先尝试 JPEG 质量压缩；
    - 如果某一片仍超限，再降低该片高度并重新切分；
    - 返回 [(图片字节, 格式说明), ...]。
    """
    image_path = Path(image_path)
    img = _open_rgb_image(image_path)
    width, height = img.size
    print(f"开始切片发送: {image_path.name}, 尺寸={width}x{height}")

    # 初始切片高度：约为宽度的 1.5 倍，适合读经长图；后续会动态缩小。
    target_height = max(200, int(width * 1.5))
    chunks = []
    top = 0
    index = 1

    while top < height:
        # 每一轮都从当前 top 开始，先按目标高度取一片。
        candidate_height = min(height - top, target_height)
        crop = img.crop((0, top, width, top + candidate_height))

        # 对当前切片逐级降质量；仍超限就缩小切片高度。
        chunk_bytes = None
        format_info = None
        current_crop = crop
        current_height = candidate_height

        while current_height > 80:
            for quality in (90, 82, 74, 66, 58, 50, 42, 35):
                candidate = _encode_jpeg(current_crop, quality)
                if len(candidate) <= max_bytes:
                    chunk_bytes = candidate
                    format_info = f"JPEG q{quality} {width}x{current_height}"
                    break
            if chunk_bytes is not None:
                break

            # 当前高度仍超限，只保留当前切片的上半部分，避免无限循环。
            current_height = max(80, int(current_height * 0.75))
            current_crop = crop.crop((0, 0, width, current_height))

        if chunk_bytes is None:
            raise ValueError(f"第 {index} 片即使压缩后仍超过 2MB，请继续缩小图片宽度或内容。")

        print(f"切片 {index}: y={top}-{top + current_height}, {len(chunk_bytes)} bytes, {format_info}")
        chunks.append((chunk_bytes, format_info))

        # 必须按实际成功切下的高度推进，否则会漏掉被舍弃的中间区域。
        top += current_height
        index += 1

    return chunks


def send_one_image(webhook_url, image_bytes, format_info):
    """发送单张已经准备好的图片二进制。"""
    md5 = hashlib.md5(image_bytes).hexdigest()
    b64 = base64.b64encode(image_bytes).decode("ascii")
    payload = {
        "msgtype": "image",
        "image": {"base64": b64, "md5": md5},
    }
    result = post_json(webhook_url, payload)
    if result.get("errcode") != 0:
        if result.get("errcode") == 40009:
            raise RuntimeError(
                "图片发送失败: 企业微信判定图片大小无效（40009）。"
                f"当前发送字节数={len(image_bytes)}，格式={format_info}；"
                "请确认图片原始大小不超过 2MB，且使用 JPG/PNG。"
            )
        raise RuntimeError(f"图片发送失败: {result}")
    print(f"图片发送成功（{format_info}）。")
    return result


def send_image(webhook_url, image_path):
    """发送群机器人图片消息。

    企业微信机器人图片消息要求：
    - base64：图片内容 Base64；
    - md5：发送图片二进制的 MD5；
    - 图片大小：Base64 编码前不超过 2MB，支持 JPG/PNG。

    为了兼容超长读经图：
    - 先尝试整体压缩；
    - 整体压缩失败时，自动按高度切片并逐张发送。
    """
    image_path = Path(image_path)

    try:
        raw, format_info = prepare_image_bytes(image_path)
        return send_one_image(webhook_url, raw, format_info)
    except ValueError as exc:
        # 只有“压缩后仍超限”才进入切片；文件不存在、无法读取等错误继续抛出。
        if "压缩后仍超过" not in str(exc):
            raise

        print(f"整体压缩未通过，改为切片发送: {exc}")
        chunks = split_long_image(image_path)
        results = []
        for index, (chunk_bytes, chunk_info) in enumerate(chunks, start=1):
            print(f"发送第 {index}/{len(chunks)} 张切片...")
            results.append(send_one_image(webhook_url, chunk_bytes, chunk_info))
            # 避免连续请求过快。
            time.sleep(0.3)
        return results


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

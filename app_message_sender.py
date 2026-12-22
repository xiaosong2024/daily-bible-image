# -*- coding: utf-8 -*-
"""
V2 企业微信自建应用消息发送模块。

用途：
- 把 V2 生成的读经图片通过企业微信「自建应用消息」发给指定企业成员；
- 成员可在企业微信 App 中接收，也可在已关注「微信插件」的个人微信中接收提醒；
- 本模块只负责发送到企业微信成员，不会自动转发到个人微信好友或外部群。

配置文件：.env
    WECOM_CORPID=企业ID
    WECOM_CORPSECRET=自建应用 Secret
    WECOM_AGENTID=自建应用 AgentId
    WECOM_TOUSER=接收成员 userid，多个用 | 分隔

命令示例：
    python app_message_sender.py --text "V2 应用消息测试"
    python app_message_sender.py --image output\\bible.png
    python app_message_sender.py --image output\\bible.png --text "今日读经图片"
"""

import argparse
import json
import mimetypes
import os
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

# 复用 V2 自己的群机器人发送模块中的图片压缩能力。
# 这仍然是 V2 分支内部复用，不导入、不调用 v1 分支。
from wecom_sender import prepare_image_bytes

# ROOT 固定为当前脚本所在的 v2 分支根目录，保证从任意工作目录启动都能读取 .env。
ROOT = Path(__file__).resolve().parent

# 企业微信 API 基础地址。
API_BASE = "https://qyapi.weixin.qq.com"

# 临时素材图片限制：2MB，支持 JPG/PNG。
IMAGE_MAX_BYTES = 2 * 1024 * 1024

# access_token 内存缓存；脚本单次运行只发送一张图，通常不会过期。
_token_cache = {"value": "", "expires_at": 0.0}


def load_env():
    """读取根目录 .env；已经存在的系统环境变量不会被覆盖。"""
    env_path = ROOT / ".env"
    if not env_path.exists():
        return

    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip())


def get_config():
    """读取并校验自建应用消息所需配置。"""
    load_env()

    config = {
        "corpid": os.environ.get("WECOM_CORPID", "").strip(),
        "corpsecret": os.environ.get("WECOM_CORPSECRET", "").strip(),
        "agentid": os.environ.get("WECOM_AGENTID", "").strip(),
        "touser": os.environ.get("WECOM_TOUSER", "").strip(),
    }

    missing = [
        key
        for key in ("corpid", "corpsecret", "agentid", "touser")
        if not config[key]
    ]
    if missing:
        raise ValueError(
            "缺少企业微信自建应用配置: "
            + ", ".join(missing)
            + "。请在根目录 .env 中填写 WECOM_CORPID、WECOM_CORPSECRET、WECOM_AGENTID、WECOM_TOUSER。"
        )

    # AgentId 接口要求整型；这里保留字符串用于请求体，发送前做一次格式校验。
    if not config["agentid"].isdigit():
        raise ValueError("WECOM_AGENTID 必须是数字，例如 1000002。")

    return config


def http_get_json(url, timeout=30):
    """发送 GET 请求并解析 JSON，用于获取 access_token。"""
    req = urllib.request.Request(url, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"HTTP {exc.code}: {detail}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"网络请求失败: {exc.reason}") from exc

    try:
        return json.loads(body)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"企业微信返回非 JSON: {body}") from exc


def http_post_json(url, payload, timeout=30):
    """发送 JSON POST 请求，用于发送应用消息。"""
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
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"HTTP {exc.code}: {detail}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"网络请求失败: {exc.reason}") from exc

    try:
        return json.loads(body)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"企业微信返回非 JSON: {body}") from exc


def get_access_token(config):
    """
    使用 CorpID + 应用 Secret 获取 access_token。

    企业微信 access_token 有有效期，这里在单次脚本进程内做简单缓存，
    并提前 5 分钟视为过期，避免临界时间请求失败。
    """
    now = time.time()
    if _token_cache["value"] and now < _token_cache["expires_at"]:
        return _token_cache["value"]

    query = urllib.parse.urlencode(
        {
            "corpid": config["corpid"],
            "corpsecret": config["corpsecret"],
        }
    )
    url = f"{API_BASE}/cgi-bin/gettoken?{query}"
    result = http_get_json(url)

    if result.get("errcode") != 0 or not result.get("access_token"):
        raise RuntimeError(f"获取 access_token 失败: {result}")

    token = result["access_token"]
    expires_in = int(result.get("expires_in", 7200))
    _token_cache["value"] = token
    _token_cache["expires_at"] = now + max(60, expires_in - 300)
    return token


def build_multipart_body(file_path, file_bytes, upload_name=None, content_type=None):
    """
    构造 multipart/form-data 请求体。

    企业微信上传临时素材要求表单字段名固定为 media，
    并包含 filename、filelength、Content-Type 等信息。
    """
    file_path = Path(file_path)
    if not file_bytes:
        raise ValueError(f"图片内容为空: {file_path}")

    if not content_type:
        content_type = mimetypes.guess_type(str(file_path))[0]
    if not content_type:
        suffix = Path(upload_name or file_path.name).suffix.lower()
        content_type = "image/png" if suffix == ".png" else "image/jpeg"

    upload_name = upload_name or file_path.name
    boundary = f"----v2bible{uuid.uuid4().hex}"
    parts = []

    # 表单字段：name="media"；filename 和 filelength 放在 Content-Disposition 中。
    parts.append(
        (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="media"; filename="{upload_name}"; '
            f"filelength={len(file_bytes)}\r\n"
            f"Content-Type: {content_type}\r\n\r\n"
        ).encode("utf-8")
    )
    parts.append(file_bytes)
    parts.append(f"\r\n--{boundary}--\r\n".encode("utf-8"))

    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


def upload_image_media(access_token, image_path):
    """上传图片到企业微信临时素材接口，返回 media_id。"""
    image_path = Path(image_path)
    if not image_path.is_file():
        raise FileNotFoundError(f"图片不存在: {image_path}")

    # 应用消息图片素材同样限制 2MB。优先复用 V2 内部压缩逻辑；
    # 若整体压缩仍失败，这里给出明确错误，不自动切片，因为应用图片消息一次只引用一个 media_id。
    image_bytes, format_info = prepare_image_bytes(image_path, IMAGE_MAX_BYTES)
    upload_name = image_path.name
    if format_info != "original":
        upload_name = f"{image_path.stem}_app.jpg"
        print(f"应用消息使用压缩后的图片: {format_info}")

    body, content_type = build_multipart_body(
        image_path,
        image_bytes,
        upload_name=upload_name,
        content_type="image/jpeg" if upload_name.lower().endswith(".jpg") else None,
    )
    url = f"{API_BASE}/cgi-bin/media/upload?{urllib.parse.urlencode({'access_token': access_token, 'type': 'image'})}"

    req = urllib.request.Request(
        url,
        data=body,
        headers={"Content-Type": content_type},
        method="POST",
    )

    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            response_body = resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"上传图片 HTTP {exc.code}: {detail}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"上传图片网络请求失败: {exc.reason}") from exc

    result = json.loads(response_body)
    if result.get("errcode") != 0 or not result.get("media_id"):
        raise RuntimeError(f"上传图片素材失败: {result}")

    print(f"图片素材上传成功，media_id={result['media_id']}")
    return result["media_id"]


def send_text_message(access_token, config, content):
    """发送自建应用文本消息。"""
    content = (content or "").strip()
    if not content:
        raise ValueError("文本内容不能为空")

    payload = {
        "touser": config["touser"],
        "msgtype": "text",
        "agentid": int(config["agentid"]),
        "text": {"content": content},
        "safe": 0,
        "enable_duplicate_check": 0,
    }
    result = http_post_json(
        f"{API_BASE}/cgi-bin/message/send?access_token={access_token}",
        payload,
    )
    if result.get("errcode") != 0:
        raise RuntimeError(f"应用文本消息发送失败: {result}")
    print(f"应用文本消息发送成功，msgid={result.get('msgid')}")
    return result


def send_image_message(access_token, config, image_path):
    """上传图片并发送自建应用图片消息。"""
    media_id = upload_image_media(access_token, image_path)

    payload = {
        "touser": config["touser"],
        "msgtype": "image",
        "agentid": int(config["agentid"]),
        "image": {"media_id": media_id},
        "safe": 0,
        "enable_duplicate_check": 0,
    }
    result = http_post_json(
        f"{API_BASE}/cgi-bin/message/send?access_token={access_token}",
        payload,
    )
    if result.get("errcode") != 0:
        raise RuntimeError(f"应用图片消息发送失败: {result}")
    print(f"应用图片消息发送成功，msgid={result.get('msgid')}")
    return result


def resolve_image_path(image_arg):
    """支持绝对路径和相对于当前分支根目录的路径。"""
    path = Path(image_arg)
    if not path.is_absolute():
        path = ROOT / path
    return path.resolve()


def main():
    parser = argparse.ArgumentParser(description="V2 企业微信自建应用消息发送")
    parser.add_argument("--image", help="要发送的图片路径，例如 output/bible.png")
    parser.add_argument("--text", help="可选：图片说明；没有图片时单独发送文本")
    parser.add_argument("--skip-text", action="store_true", help="有图片时不发送文字")
    args = parser.parse_args()

    if not args.image and not args.text:
        parser.error("至少提供 --image 或 --text")

    try:
        config = get_config()
        access_token = get_access_token(config)

        # 有图片且未指定跳过文字时，先发送文字说明，再发送图片。
        if args.text and not args.skip_text:
            send_text_message(access_token, config, args.text)
            time.sleep(0.5)

        if args.image:
            image_path = resolve_image_path(args.image)
            print(f"准备发送应用图片: {image_path}")
            send_image_message(access_token, config, image_path)
        else:
            print("应用文本消息发送成功。")

        return 0
    except Exception as exc:
        print(f"应用消息发送失败: {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

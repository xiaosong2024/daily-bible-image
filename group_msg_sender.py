# -*- coding: utf-8 -*-
"""
V2 企业微信「客户联系 - 企业群发」发送模块。

用途：
- 把 V2 生成的读经图片创建为企业群发任务；
- 接口不会直接发给客户/客户群，而是通知成员在企业微信里确认后发送；
- 支持客户单聊（single）和客户群（group）两种模式。

配置文件：.env
    WECOM_CORPID=企业ID
    WECOM_CONTACT_SECRET=客户联系 Secret（优先）
    WECOM_CORPSECRET=自建应用 Secret（客户联系 Secret 未配置时兜底）
    WECOM_GROUP_SENDER=群发成员 userid，例如 ZhangWeiSong
    WECOM_GROUP_CHAT_IDS=客户群 chat_id，多个用英文逗号分隔
    WECOM_EXTERNAL_USERIDS=客户 external_userid，多个用英文逗号分隔

命令示例：
    python group_msg_sender.py --image output\\bible.png --text "今日读经图片"
    python group_msg_sender.py --image output\\bible.png --chat-type group
    python group_msg_sender.py --image output\\bible.png --chat-type single --external-userid woXXX
    python group_msg_sender.py --list-groups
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

# 复用 V2 自己的图片压缩能力；仍然是 V2 分支内部复用，不导入 v1 分支。
from wecom_sender import prepare_image_bytes

ROOT = Path(__file__).resolve().parent
API_BASE = "https://qyapi.weixin.qq.com"

# 客户联系群发图片走临时素材接口，图片限制 2MB，支持 JPG/PNG。
IMAGE_MAX_BYTES = 2 * 1024 * 1024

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


def split_csv(value):
    """把英文逗号/分号/竖线分隔的配置拆成去空后的列表。"""
    if not value:
        return []
    normalized = value.replace(";", ",").replace("|", ",")
    return [item.strip() for item in normalized.split(",") if item.strip()]


def get_config():
    """读取客户联系企业群发所需配置。"""
    load_env()

    config = {
        "corpid": os.environ.get("WECOM_CORPID", "").strip(),
        "contact_secret": os.environ.get("WECOM_CONTACT_SECRET", "").strip(),
        "app_secret": os.environ.get("WECOM_CORPSECRET", "").strip(),
        "sender": os.environ.get("WECOM_GROUP_SENDER", "").strip(),
        "chat_ids": split_csv(os.environ.get("WECOM_GROUP_CHAT_IDS", "")),
        "external_userids": split_csv(os.environ.get("WECOM_EXTERNAL_USERIDS", "")),
    }

    if not config["corpid"]:
        raise ValueError("缺少 WECOM_CORPID，请在根目录 .env 中填写企业 ID。")
    if not (config["contact_secret"] or config["app_secret"]):
        raise ValueError(
            "缺少客户联系 Secret：建议填写 WECOM_CONTACT_SECRET；"
            "也可以复用 WECOM_CORPSECRET，但该自建应用需已配置到客户联系可调用应用。"
        )

    return config


def http_get_json(url, timeout=30):
    """发送 GET 请求并解析 JSON。"""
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
    """发送 JSON POST 请求并解析 JSON。"""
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
    """使用客户联系 Secret 或自建应用 Secret 获取 access_token。"""
    now = time.time()
    if _token_cache["value"] and now < _token_cache["expires_at"]:
        return _token_cache["value"]

    secret = config["contact_secret"] or config["app_secret"]
    query = urllib.parse.urlencode({"corpid": config["corpid"], "corpsecret": secret})
    result = http_get_json(f"{API_BASE}/cgi-bin/gettoken?{query}")

    if result.get("errcode") != 0 or not result.get("access_token"):
        raise RuntimeError(f"获取 access_token 失败: {result}")

    token = result["access_token"]
    expires_in = int(result.get("expires_in", 7200))
    _token_cache["value"] = token
    _token_cache["expires_at"] = now + max(60, expires_in - 300)
    return token


def build_multipart_body(file_path, file_bytes, upload_name=None, content_type=None):
    """构造 multipart/form-data 请求体，表单字段名固定为 media。"""
    file_path = Path(file_path)
    if not file_bytes:
        raise ValueError(f"图片内容为空: {file_path}")

    if not content_type:
        content_type = mimetypes.guess_type(str(file_path))[0]
    if not content_type:
        suffix = Path(upload_name or file_path.name).suffix.lower()
        content_type = "image/png" if suffix == ".png" else "image/jpeg"

    upload_name = upload_name or file_path.name
    boundary = f"----v2group{uuid.uuid4().hex}"
    parts = [
        (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="media"; filename="{upload_name}"; '
            f"filelength={len(file_bytes)}\r\n"
            f"Content-Type: {content_type}\r\n\r\n"
        ).encode("utf-8"),
        file_bytes,
        f"\r\n--{boundary}--\r\n".encode("utf-8"),
    ]
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


def upload_image_media(access_token, image_path):
    """上传图片到临时素材接口，返回 media_id。"""
    image_path = Path(image_path)
    if not image_path.is_file():
        raise FileNotFoundError(f"图片不存在: {image_path}")

    image_bytes, format_info = prepare_image_bytes(image_path, IMAGE_MAX_BYTES)
    upload_name = image_path.name
    if format_info != "original":
        upload_name = f"{image_path.stem}_group.jpg"
        print(f"企业群发使用压缩后的图片: {format_info}")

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


def list_customer_groups(access_token, owner_userid=None, limit=100):
    """拉取配置过客户群管理的客户群列表，便于确认 chat_id。"""
    payload = {
        "status_filter": 0,
        "limit": limit,
    }
    if owner_userid:
        payload["owner_filter"] = {"userid_list": [owner_userid]}

    result = http_post_json(
        f"{API_BASE}/cgi-bin/externalcontact/groupchat/list?access_token={access_token}",
        payload,
    )
    if result.get("errcode") != 0:
        raise RuntimeError(f"获取客户群列表失败: {result}")
    return result.get("group_chat_list", [])


def create_group_msg_template(access_token, config, chat_type, image_path=None, text=None,
                              external_userids=None, chat_ids=None, sender=None,
                              allow_select=False):
    """创建企业群发任务；成功后只代表任务已创建，仍需成员确认。"""
    chat_type = (chat_type or "single").strip().lower()
    if chat_type not in ("single", "group"):
        raise ValueError("chat-type 只支持 single 或 group")

    payload = {"chat_type": chat_type}

    if text and text.strip():
        payload["text"] = {"content": text.strip()}

    attachments = []
    if image_path:
        media_id = upload_image_media(access_token, image_path)
        attachments.append({"msgtype": "image", "image": {"media_id": media_id}})
    if attachments:
        payload["attachments"] = attachments

    if not payload.get("text") and not payload.get("attachments"):
        raise ValueError("至少提供 --image 或 --text")

    final_sender = (sender or config["sender"]).strip()
    if chat_type == "group":
        if not final_sender:
            raise ValueError("客户群群发必须指定 sender，例如 WECOM_GROUP_SENDER=ZhangWeiSong")
        payload["sender"] = final_sender
        final_chat_ids = chat_ids or config["chat_ids"]
        if not final_chat_ids:
            raise ValueError("客户群群发缺少 chat_id：用 --chat-id 或 WECOM_GROUP_CHAT_IDS 配置")
        payload["chat_id_list"] = final_chat_ids
    else:
        final_external_userids = external_userids or config["external_userids"]
        if final_external_userids:
            payload["external_userid"] = final_external_userids
        elif final_sender:
            # 只给 sender 时，相当于选取该成员所有客户；这是官方支持的方式。
            payload["sender"] = final_sender
        else:
            raise ValueError(
                "客户单聊群发缺少目标：用 --external-userid 指定客户，"
                "或配置 WECOM_GROUP_SENDER 后向该成员的全部客户群发。"
            )
        payload["allow_select"] = bool(allow_select)

    result = http_post_json(
        f"{API_BASE}/cgi-bin/externalcontact/add_msg_template?access_token={access_token}",
        payload,
    )
    if result.get("errcode") != 0:
        raise RuntimeError(f"创建企业群发任务失败: {result}")

    print("企业群发任务已创建，但还没有直接发送。")
    print(f"msgid={result.get('msgid')}")
    fail_list = result.get("fail_list") or []
    if fail_list:
        print(f"无效或无法发送的目标: {fail_list}")
    print("下一步：打开企业微信手机端 -> 工作台/消息 -> 群发助手，找到待发送任务并确认。")
    return result


def resolve_image_path(image_arg):
    """支持绝对路径和相对于当前分支根目录的路径。"""
    path = Path(image_arg)
    if not path.is_absolute():
        path = ROOT / path
    return path.resolve()


def main():
    parser = argparse.ArgumentParser(description="V2 企业微信客户联系企业群发")
    parser.add_argument("--image", help="要群发的图片路径，例如 output/bible.png")
    parser.add_argument("--text", help="图片说明；没有图片时单独发送文字")
    parser.add_argument("--chat-type", choices=["single", "group"], default="single",
                        help="single=客户单聊，group=客户群；默认 single")
    parser.add_argument("--external-userid", action="append", help="客户 external_userid，可重复传入")
    parser.add_argument("--chat-id", action="append", help="客户群 chat_id，可重复传入")
    parser.add_argument("--sender", help="群发成员 userid；默认读取 WECOM_GROUP_SENDER")
    parser.add_argument("--allow-select", action="store_true", help="客户单聊时允许成员重新选择客户")
    parser.add_argument("--list-groups", action="store_true", help="只列出应用可见范围内的客户群")
    args = parser.parse_args()

    try:
        config = get_config()
        access_token = get_access_token(config)

        if args.list_groups:
            groups = list_customer_groups(access_token, config["sender"] or None)
            if not groups:
                print("没有返回客户群。请确认客户联系权限、应用可见范围和群主配置。")
                return 0
            for group in groups:
                print(json.dumps(group, ensure_ascii=False))
            return 0

        if not args.image and not args.text:
            parser.error("至少提供 --image 或 --text；或使用 --list-groups 查看客户群")

        image_path = resolve_image_path(args.image) if args.image else None
        if image_path and not image_path.is_file():
            raise FileNotFoundError(f"图片不存在: {image_path}")

        return create_group_msg_template(
            access_token,
            config,
            chat_type=args.chat_type,
            image_path=image_path,
            text=args.text,
            external_userids=args.external_userid,
            chat_ids=args.chat_id,
            sender=args.sender,
            allow_select=args.allow_select,
        )
    except Exception as exc:
        print(f"企业群发失败: {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

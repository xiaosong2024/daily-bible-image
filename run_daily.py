# -*- coding: utf-8 -*-
"""
V2 每日读经编排入口（统一启动文件名 run_daily.py）。

V2 是独立版本：
- 使用 daily_bible.py 抓取、清洗、排版并生成图片；
- 使用 wecom_sender.py 通过企业微信群机器人发送；
- 不导入、不调用 v1 分支中的任何文件。

默认行为：
    python run_daily.py
    自动生成读经图片，但不调用企业微信发送。

真实发送到群机器人：
    python run_daily.py --send

真实发送到企业微信自建应用成员：
    python run_daily.py --send --app

创建客户联系企业群发任务（成员手机端确认后发送）：
    python run_daily.py --send --group
    python run_daily.py --send --group --group-chat

指定日期生成并发送：
    python run_daily.py --date 2026-12-22 --send

直接发送已有图片：
    python run_daily.py --image output\\bible.png --text "今日读经图片"

只发送文字：
    python run_daily.py --text "测试消息"
"""

# =========================
# 1. 导入 Python 标准库
# =========================
# argparse：解析命令行参数，例如 --date、--send、--image。
import argparse
# datetime：生成日志时间戳。
import datetime
# os：复制当前环境变量，并设置子进程编码。
import os
# subprocess：以子进程方式调用 V2 自己的生成和发送脚本。
import subprocess
# sys：获取当前 Python 解释器路径，保证子进程使用同一个 Python。
import sys
# traceback：捕获并记录未处理异常的完整堆栈。
import traceback
# Path：跨平台处理文件和目录路径。
from pathlib import Path

# =========================
# 2. 定义 V2 运行路径
# =========================
# ROOT 表示当前 run_daily.py 所在目录，也就是 v2 分支根目录。
# 使用 __file__ 可以避免因为启动命令所在目录不同而找不到文件。
ROOT = Path(__file__).resolve().parent

# LOG_DIR 是 V2 的日志目录：logs/。
LOG_DIR = ROOT / "logs"
# exist_ok=True 表示目录已存在时不报错。
LOG_DIR.mkdir(exist_ok=True)

# ORCH_LOG 是编排入口自己的日志文件：logs/run_daily.log。
ORCH_LOG = LOG_DIR / "run_daily.log"

# GENERATOR 是 V2 自己的图片生成脚本：daily_bible.py。
GENERATOR = ROOT / "daily_bible.py"

# SENDER 是实际负责调用企业微信群机器人的脚本：wecom_sender.py。
SENDER = ROOT / "wecom_sender.py"

# APP_SENDER 是企业微信自建应用消息脚本：app_message_sender.py。
APP_SENDER = ROOT / "app_message_sender.py"

# GROUP_SENDER 是企业微信客户联系企业群发脚本：group_msg_sender.py。
GROUP_SENDER = ROOT / "group_msg_sender.py"


# =========================
# 3. 日志函数
# =========================
def log(message):
    """
    输出一条带时间戳的日志。

    做两件事：
    1. 打印到控制台，方便人工运行时实时查看；
    2. 追加写入 logs/run_daily.log，方便事后排查。
    """
    # 拼接日志行，格式示例：[2026-12-22 13:30:00] 发送命令...
    line = f"[{datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] {message}"

    # flush=True 保证日志立即输出，避免程序异常退出时缓冲区内容丢失。
    # 这里捕获打印异常，是为了避免某些 Windows 控制台编码问题影响主流程。
    try:
        print(line, flush=True)
    except Exception:
        pass

    # 以追加模式打开日志文件；encoding="utf-8" 避免中文乱码。
    with ORCH_LOG.open("a", encoding="utf-8") as f:
        f.write(line + "\n")


# =========================
# 4. 调用 V2 图片生成脚本
# =========================
def run_generator(date=None, pid=None):
    """
    调用 V2 自己的 daily_bible.py 生成读经图片。

    参数：
    - date：可选，格式 YYYY-MM-DD；不传时生成脚本默认生成明天内容。
    - pid：可选，直接指定读经页面 pid；优先级高于 date。

    返回：
    - (returncode, stdout_text)
    """
    if not GENERATOR.is_file():
        log(f"找不到 V2 图片生成脚本: {GENERATOR}")
        return 2, ""

    # 使用当前 Python 解释器执行 V2 自己的生成脚本。
    cmd = [sys.executable, str(GENERATOR)]

    # V2 的 daily_bible.py 支持：
    # python daily_bible.py --date 2026-12-22
    # python daily_bible.py 123456
    if pid:
        cmd.append(str(pid))
    elif date:
        cmd += ["--date", date]

    log("执行图片生成命令: " + " ".join(cmd))

    # 复制当前环境变量，并强制子进程使用 UTF-8 输出。
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"

    # 生成脚本可能运行较久，这里捕获输出，便于统一写入编排日志。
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
            log("  [generator] " + line)

    if p.stderr:
        for line in p.stderr.splitlines():
            log("  [generator-stderr] " + line)

    log(f"图片生成脚本退出码: {p.returncode}")
    return p.returncode, p.stdout or ""


def parse_image_path(stdout):
    """
    从 V2 生成脚本的标准输出中解析图片绝对路径。

    daily_bible.py 成功后会 print(img_path)，日志中也可能出现
    “图片已生成: C:\\...\\bible_xxx.png”。

    解析策略：
    1. 收集所有以 .png 结尾的行；
    2. 倒序检查，优先返回最后一个真实存在的文件；
    3. 如果输出里没有解析到，则取 output 目录中最新修改的 PNG。
    """
    candidates = []

    for raw_line in stdout.splitlines():
        line = raw_line.strip()
        if line.lower().endswith(".png"):
            candidates.append(line)

    # 倒序查找，因为最后打印的路径通常是本次生成结果。
    for path in reversed(candidates):
        if os.path.isfile(path):
            return path

    # 兜底：如果生成脚本输出格式变化，就从根目录 output 找最新图片。
    output_dir = ROOT / "output"
    if output_dir.is_dir():
        png_files = [
            str(path)
            for path in output_dir.iterdir()
            if path.is_file() and path.suffix.lower() == ".png"
        ]
        if png_files:
            latest = max(png_files, key=os.path.getmtime)
            if os.path.isfile(latest):
                return latest

    return None


# =========================
# 5. 调用企业微信发送脚本
# =========================
def run_sender(image=None, text=None, skip_text=False, channel="webhook", chat_type="single"):
    """
    以子进程方式运行 V2 的发送脚本。

    参数：
    - image：可选，要发送的本地图片路径；
    - text：可选，图片附带文字，或单独发送的文字；
    - skip_text：可选，有图片时是否跳过文字消息；
    - channel：发送通道。webhook 表示群机器人，app 表示自建应用消息，group 表示企业群发；
    - chat_type：企业群发目标类型，single 为客户单聊，group 为客户群。

    返回：
    - 子进程退出码。0 表示成功，非 0 表示失败。
    """
    # webhook 走群机器人；app 走自建应用消息；group 走客户联系企业群发。
    if channel == "app":
        sender_script = APP_SENDER
    elif channel == "group":
        sender_script = GROUP_SENDER
    else:
        sender_script = SENDER

    # 使用当前 Python 解释器执行发送脚本，避免系统里多个 Python 版本混用。
    cmd = [sys.executable, str(sender_script)]

    # 如果传入了图片，就追加 --image 参数。
    if image:
        cmd += ["--image", str(image)]

    # 如果传入了文字，就追加 --text 参数。
    if text:
        cmd += ["--text", text]

    # 如果要求跳过文字，就追加 --skip-text 开关。
    if skip_text:
        cmd.append("--skip-text")

    # 企业群发脚本需要指定客户单聊或客户群。
    if channel == "group":
        cmd += ["--chat-type", chat_type]

    # 记录实际执行的命令，方便人工核对参数和路径。
    log("执行发送命令: " + " ".join(cmd))

    # 复制当前进程环境变量，再补充 UTF-8 输出编码。
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"

    # 启动子进程执行发送脚本。
    # cwd 设置为当前分支根目录，保证脚本内部的相对路径和 .env 读取位置正确。
    p = subprocess.run(
        cmd,
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
    )

    # 把子进程的标准输出逐行写入编排日志，并加上 [sender] 前缀。
    if p.stdout:
        for line in p.stdout.splitlines():
            log("  [sender] " + line)

    # 把子进程的错误输出逐行写入编排日志，并加上 [stderr] 前缀。
    if p.stderr:
        for line in p.stderr.splitlines():
            log("  [stderr] " + line)

    # 记录发送脚本的退出码，便于任务计划程序或后续自动化判断成败。
    log(f"{channel} 发送脚本退出码: {p.returncode}")
    return p.returncode


# =========================
# 6. 解析已有图片路径
# =========================
def resolve_existing_image(image_arg: str) -> Path:
    """
    把命令行传入的图片路径解析为绝对路径，并检查文件是否存在。

    相对路径默认相对于当前分支根目录解析，而不是终端当前目录。
    """
    image_path = Path(image_arg)
    if not image_path.is_absolute():
        image_path = ROOT / image_path

    if not image_path.is_file():
        raise FileNotFoundError(f"图片不存在: {image_path}")

    return image_path


# =========================
# 7. 命令行参数和主流程
# =========================
def main():
    """
    V2 入口主函数。

    默认模式：
    - 不带参数运行：自动生成图片，但不发送。

    发送模式：
    - 加 --send：生成图片并真实发送到默认群机器人；
    - 加 --send --app：生成图片并通过企业微信自建应用消息发送。

    调试模式：
    - --image：跳过生成，直接发送指定图片；
    - --text：单独发送文字，或作为图片说明；
    - --date / --pid：指定生成日期或读经页面。
    """
    # 创建命令行参数解析器。
    parser = argparse.ArgumentParser(description="V2 每日读经企业微信推送")

    # 图片生成相关参数。
    parser.add_argument(
        "--date",
        help="生成指定日期 YYYY-MM-DD；不传时生成脚本默认生成明天内容",
    )
    parser.add_argument(
        "--pid",
        help="直接指定读经页面 pid；优先级高于 --date",
    )

    # 发送相关参数。
    parser.add_argument(
        "--image",
        help="直接发送指定图片；传入后跳过自动生成",
    )
    parser.add_argument(
        "--text",
        default="",
        help="图片附带文字，或单独发送文字",
    )
    parser.add_argument(
        "--skip-text",
        action="store_true",
        help="有图片时不发送文字",
    )
    parser.add_argument(
        "--send",
        action="store_true",
        help="真实发送；默认走群机器人，配合 --app 可走自建应用消息",
    )
    parser.add_argument(
        "--app",
        action="store_true",
        help="配合 --send 使用：通过企业微信自建应用消息发给 WECOM_TOUSER",
    )
    parser.add_argument(
        "--group",
        action="store_true",
        help="配合 --send 使用：创建客户联系企业群发任务，成员手机端确认后发送",
    )
    parser.add_argument(
        "--group-chat",
        action="store_true",
        help="配合 --group 使用：群发目标为客户群；默认是客户单聊",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="显式声明只生成/检查，不发送；与默认行为一致",
    )

    # 解析命令行参数。
    args = parser.parse_args()

    # --send 和 --dry-run 同时出现时属于冲突参数，提前终止。
    if args.send and args.dry_run:
        parser.error("--send 和 --dry-run 不能同时使用")

    # 最终是否真实发送：只有显式传入 --send 才发送。
    # 默认行为是不发送，避免误发。
    should_send = args.send and not args.dry_run

    # 初始化最终要发送的图片路径。
    image_path: Path | None = None

    # 第一步：确定图片来源。
    # 优先级：显式 --image > 默认自动生成 > 仅文字消息。
    if args.image:
        # 如果用户直接指定图片，就检查文件是否存在，并跳过生成。
        image_path = resolve_existing_image(args.image)
        log(f"使用指定图片: {image_path}")

    else:
        # 默认进入自动生成流程：调用 V2 自己的 daily_bible.py。
        rc, output = run_generator(date=args.date, pid=args.pid)
        if rc != 0:
            log(f"图片生成失败（退出码 {rc}），终止编排，不进入发送步骤。")
            return rc or 1

        generated_path = parse_image_path(output)
        if not generated_path:
            log("未能从生成脚本输出中解析到图片路径，终止编排。")
            return 2

        image_path = Path(generated_path)
        log(f"本次生成图片: {image_path}")

    # 如果没有图片，也没有文字，就没有可发送内容。
    if image_path is None and not args.text:
        parser.error("至少提供 --image 或 --text；正常运行可直接执行 python run_daily.py")

    # 第二步：如果不发送，只输出当前准备结果。
    if not should_send:
        if image_path:
            log(f"当前为不发送模式，图片已准备好: {image_path}")
        if args.text:
            log(f"当前为不发送模式，文字内容: {args.text}")
        log("未调用企业微信发送接口；确认无误后可加 --send 真实发送。")
        return 0

    # 第三步：真实发送。
    # 默认走群机器人 Webhook；--app 走自建应用消息；--group 走客户联系企业群发。
    # 有图片时传给对应发送脚本；文字可以单独发送，也可以随图片一起发送。
    if args.group and args.app:
        parser.error("--group 和 --app 不能同时使用")
    channel = "group" if args.group else ("app" if args.app else "webhook")
    chat_type = "group" if args.group_chat else "single"
    log(f"本次发送通道: {channel}" + (f"，群发类型: {chat_type}" if channel == "group" else ""))
    return run_sender(
        image=image_path,
        text=args.text,
        skip_text=args.skip_text,
        channel=channel,
        chat_type=chat_type,
    )


# =========================
# 8. Python 脚本启动入口
# =========================
if __name__ == "__main__":
    # 调用 main()，并把返回值作为进程退出码。
    # 例如：0 成功，1 发送失败，2 参数或图片生成错误。
    try:
        raise SystemExit(main())
    except Exception:
        # 如果出现未预期异常，记录完整堆栈到日志，然后继续抛出，保留原始错误信息。
        log("V2 编排异常:\n" + traceback.format_exc())
        raise

# -*- coding: utf-8 -*-
"""
每日读经一键编排脚本（默认安全模式：只生成图片 + 微信 dry-run，不真实发送）

两步串联：
  1) 调用 daily_bible.py 生成目标日期图片，并从其输出解析图片绝对路径；
  2) 调用 wechat_sender.py，把该图片发到指定微信群。

安全开关：
  - 不加 --send：第二步只做 dry-run（图片放入微信输入框，不点击发送）；
  - 加 --send：第二步真实点击发送；
  - --skip-generate --image <路径>：跳过生成，直接发送已存在的图片（单独调试发送环节）。

常用命令（在本文件所在目录打开 CMD / PowerShell）：
  python run_daily.py                         # 生成明天图片 + dry-run（不发送），默认开启鼠标调试
  python run_daily.py --send                  # 生成明天图片 + 真实发送，默认开启鼠标调试
  python run_daily.py --date 2026-12-16 --send
  python run_daily.py --skip-generate --image "C:\\...\\output\\bible_xxx.png" --send
  python run_daily.py --no-debug              # 关闭步骤浮层、慢速移动和调试截图
  python run_daily.py --step-through          # 每一步等待回车继续

说明：
  - 本脚本用 subprocess 依次调用两个独立脚本，进程隔离、互不污染；
  - 第一版不做自动重试，避免“其实已发送但脚本误判失败”导致重复发图；
  - 默认调试模式会把 --debug-mouse 透传给 wechat_sender.py；
  - 发送过程的实时日志见 logs/wechat_sender.log，编排日志见 logs/run_daily.log。
"""

import argparse
import os
import subprocess
import sys
import traceback
import datetime

# ROOT：本编排脚本所在目录，两个被调用脚本和 logs/output 都在这下面
ROOT = os.path.dirname(os.path.abspath(__file__))
DAILY_SCRIPT = os.path.join(ROOT, "daily_bible.py")
SENDER_SCRIPT = os.path.join(ROOT, "wechat_sender.py")
LOG_DIR = os.path.join(ROOT, "logs")
os.makedirs(LOG_DIR, exist_ok=True)
ORCH_LOG = os.path.join(LOG_DIR, "run_daily.log")


def log(msg):
    """同时打印到控制台并追加写入 logs/run_daily.log。

    pythonw.exe 无控制台时 sys.stdout 可能为 None，此时忽略 print，只保留文件日志。
    """
    line = f"[{datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] {msg}"
    try:
        print(line, flush=True)
    except Exception:
        pass
    with open(ORCH_LOG, "a", encoding="utf-8") as f:
        f.write(line + "\n")


def run_script(cmd, inherit_console=False):
    """运行一个子脚本，捕获其输出并写入编排日志。

    参数：
        cmd: 完整命令列表，例如 [sys.executable, "daily_bible.py", "--date", "2026-12-16"]。
        inherit_console: True 时让子进程直接继承当前控制台，便于实时查看 GUI 调试步骤；
                         同时仍捕获输出写入编排日志。
    返回：
        (returncode, stdout_text)。
    """
    log("执行命令: " + " ".join(cmd))

    # 强制子进程标准输出按 UTF-8 编码，避免 Windows 中文控制台乱码
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"

    if inherit_console:
        # 调试模式下不捕获 stdout/stderr，让 wechat_sender 的 print 和 input() 直接进入当前 CMD。
        p = subprocess.run(cmd, cwd=ROOT, env=env)
        log(f"子进程退出码: {p.returncode}")
        return p.returncode, ""

    p = subprocess.run(
        cmd,
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
    )

    # 把子进程的标准输出/错误逐行转发到编排日志，方便事后统一排查
    if p.stdout:
        for line in p.stdout.splitlines():
            log("  [子进程] " + line)
    if p.stderr:
        for line in p.stderr.splitlines():
            log("  [stderr] " + line)
    log(f"子进程退出码: {p.returncode}")
    return p.returncode, p.stdout or ""


def parse_image_path(stdout):
    """从 daily_bible.py 的标准输出里解析图片绝对路径。

    daily_bible.py 的 main() 最后会 print(img_path)，且日志行里也可能出现
    “图片已生成: C:\\...\\x.png”。这里收集所有以 .png 结尾的行，倒序取第一个
    真实存在的文件；带中文前缀的日志行不是合法路径，os.path.isfile 会失败并跳过。

    兜底：若输出里没解析到，就取 output 目录下修改时间最新的 png。
    """
    candidates = []
    for line in stdout.splitlines():
        line = line.strip()
        if line.lower().endswith(".png"):
            candidates.append(line)

    for path in reversed(candidates):
        if os.path.isfile(path):
            return path

    out_dir = os.path.join(ROOT, "output")
    if os.path.isdir(out_dir):
        pngs = [
            os.path.join(out_dir, f)
            for f in os.listdir(out_dir)
            if f.lower().endswith(".png")
        ]
        if pngs:
            latest = max(pngs, key=os.path.getmtime)
            if os.path.isfile(latest):
                return latest
    return None


def main():
    """编排主入口：先生成/取图，再调用微信发送脚本。返回进程退出码。"""
    parser = argparse.ArgumentParser(description="每日读经：生成图片并发送到微信群")

    # 生成相关参数
    parser.add_argument("--date", help="生成指定日期 YYYY-MM-DD；默认生成明天")
    parser.add_argument("--pid", help="直接指定读经 pid（优先于 --date）")

    # 发送相关参数
    parser.add_argument("--group", default="每日读经测试群", help="目标微信群准确名称")
    parser.add_argument("--send", action="store_true", help="真实发送；默认 dry-run 不发送")
    parser.add_argument("--no-search", action="store_true", help="跳过搜索群（已手动打开群聊时调试）")

    # 调试参数：跳过生成，直接发已有图片
    parser.add_argument("--skip-generate", action="store_true", help="跳过生成，直接发送 --image")
    parser.add_argument("--image", help="配合 --skip-generate：要发送的图片绝对路径")

    # 默认开启鼠标可视化调试；只有显式传 --no-debug 才关闭
    parser.add_argument(
        "--no-debug",
        action="store_true",
        help="关闭鼠标可视化调试；默认开启步骤浮层、慢速移动和调试截图",
    )
    parser.add_argument(
        "--step-through",
        action="store_true",
        help="每一步等待回车继续；默认不暂停",
    )

    args = parser.parse_args()
    args.debug_mouse = not args.no_debug

    # 第一步：生成图片，或直接使用指定的已有图片
    if args.skip_generate:
        img_path = args.image
        if not img_path or not os.path.isfile(img_path):
            log(f"--skip-generate 需要有效的 --image，当前值: {img_path!r}")
            return 2
        log(f"跳过生成，使用指定图片: {img_path}")
    else:
        gen_cmd = [sys.executable, DAILY_SCRIPT]
        if args.pid:
            gen_cmd.append(args.pid)
        elif args.date:
            gen_cmd += ["--date", args.date]

        rc, out = run_script(gen_cmd)
        if rc != 0:
            log(f"图片生成失败（退出码 {rc}），终止编排，不进入发送步骤。")
            return rc or 1

        img_path = parse_image_path(out)
        if not img_path:
            log("未能从生成脚本输出中解析到图片路径，终止编排。")
            return 2
        log(f"本次待发送图片: {img_path}")

    # 第二步：调用微信发送脚本（默认 dry-run，加 --send 才真实发送）
    send_cmd = [
        sys.executable,
        SENDER_SCRIPT,
        "--group",
        args.group,
        "--image",
        img_path,
    ]
    if args.send:
        send_cmd.append("--send")
    if args.no_search:
        send_cmd.append("--no-search")
    if args.debug_mouse:
        send_cmd.append("--debug-mouse")
    if args.step_through:
        send_cmd.append("--step-through")

    # 调试模式下让 sender 的浮层、日志和逐步暂停直接使用当前控制台
    rc, _ = run_script(send_cmd, inherit_console=args.debug_mouse)
    if rc != 0:
        log(f"微信发送失败（退出码 {rc}）。请查看 logs/wechat_sender.log 与 screenshots/ 目录。")
        return rc or 1

    if args.send:
        log("编排完成：已真实发送，请在群内核对图片是否收到。")
    else:
        log("编排完成：当前为 dry-run，图片已放入微信输入框但未发送；确认无误后加 --send 真实发送。")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception:
        log("编排脚本异常:\n" + traceback.format_exc())
        raise

# -*- coding: utf-8 -*-
"""
morning_brief.py —— 开机工作提醒弹窗

作用：
    每次启动时读取同目录下的 tasks.md，解析「进行中 / 待办 / 已完成」三个分区，
    用 tkinter 弹出一个置顶窗口，展示当前手上的工作、进度和卡点。

设计原则：
    1. 核心只依赖 Python 标准库（tkinter / re / pathlib / datetime）；语音朗读为可选增强，
       使用 Windows 自带 SAPI + comtypes，缺失时自动降级为纯文字弹窗。
    2. 数据源只有 tasks.md，改清单即可改变弹窗内容，不用改本脚本。
    3. 解析失败时也不崩溃，会在弹窗里给出提示。
    4. 弹窗居中、可滚动、可语音朗读；点「知道了」或关闭窗口即退出，不常驻后台。

手动测试：
    python morning_brief.py
"""

from __future__ import annotations

import re
import sys
import threading
import datetime
from pathlib import Path

# ---------------------------------------------------------------------------
# 路径与常量
# ---------------------------------------------------------------------------

# 脚本所在目录。tasks.md 与本脚本放在同一个文件夹里。
BASE_DIR = Path(__file__).resolve().parent
TASKS_FILE = BASE_DIR / "tasks.md"

# 弹窗中「已完成」分区最多显示多少条，避免窗口过长。
MAX_DONE_ITEMS = 8

# 分区标题 -> 内部 key 的映射。只识别这三个二级标题。
SECTION_MAP = {
    "进行中": "doing",
    "待办": "todo",
    "已完成": "done",
}

# 分区对应的展示颜色（标题色），让窗口层次更清楚。
SECTION_COLORS = {
    "doing": "#C0392B",  # 进行中：偏红，最醒目
    "todo": "#B7791F",   # 待办：琥珀色
    "done": "#2F855A",   # 已完成：绿色
}


# ---------------------------------------------------------------------------
# 解析 tasks.md
# ---------------------------------------------------------------------------

def parse_tasks(md_path: Path) -> dict:
    """把 tasks.md 解析成结构化字典。

    返回结构：
        {
            "doing": [{"text": str, "sub": [str, ...]}, ...],
            "todo":  [ ... ],
            "done":  [ ... ],
        }

    解析规则（刻意保持简单，方便手工编辑）：
        - 只认二级标题 `## 进行中` / `## 待办` / `## 已完成`。
        - 一级标题 `#`、引用 `>`、空行、普通说明文字忽略。
        - 任务条目以 `- [ ]` 或 `- [x]` 开头。
        - 任务条目下面缩进的 `进度：` / `卡点：` 等行，作为该条目的补充说明 sub。
        - 已完成条目同样解析，但展示时只取最近 MAX_DONE_ITEMS 条。
    """
    result = {"doing": [], "todo": [], "done": []}

    if not md_path.exists():
        return result

    # utf-8-sig 可以兼容带 BOM 的文件；errors="replace" 防止个别乱码导致崩溃。
    lines = md_path.read_text(encoding="utf-8-sig", errors="replace").splitlines()

    current = None          # 当前分区 key：doing / todo / done / None
    current_item = None     # 当前正在收集的任务条目字典

    # 匹配任务行：- [ ] 或 - [x]，捕获括号内状态和后面的文字。
    task_re = re.compile(r"^\s*-\s*\[([ xX])\]\s*(.+?)\s*$")
    # 匹配二级标题：## 进行中
    heading_re = re.compile(r"^##\s*(.+?)\s*$")

    for raw in lines:
        line = raw.rstrip()

        # 二级标题：切换当前分区。
        m_head = heading_re.match(line)
        if m_head:
            title = m_head.group(1)
            current = SECTION_MAP.get(title)
            current_item = None
            continue

        # 一级标题、引用说明、空行：不处理（空行结束当前条目收集）。
        if line.startswith("#") or line.startswith(">") or not line.strip():
            current_item = None
            continue

        # 任务条目行。
        m_task = task_re.match(line)
        if m_task and current is not None:
            checked = m_task.group(1).lower() == "x"
            text = m_task.group(2)
            # 已完成分区里的条目统一标记为完成；其它分区按 [ ]/[x] 判定。
            item = {"text": text, "sub": [], "done": checked or current == "done"}
            result[current].append(item)
            current_item = item
            continue

        # 缩进的补充说明行（如「  - 进度：...」或「    卡点：...」）。
        # 只在已经有当前任务条目时收集，避免把零散文字挂错位置。
        if current_item is not None and (line.startswith("  ") or line.startswith("\t")):
            sub_text = line.strip().lstrip("-").strip()
            if sub_text:
                current_item["sub"].append(sub_text)

    # 已完成分区只保留最近若干条（文件里越靠下越新，所以取末尾）。
    if len(result["done"]) > MAX_DONE_ITEMS:
        result["done"] = result["done"][-MAX_DONE_ITEMS:]

    return result


# ---------------------------------------------------------------------------
# 语音朗读（Windows 自带 SAPI，离线；comtypes 缺失时静默降级）
# ---------------------------------------------------------------------------

def _greeting() -> str:
    """按当前小时返回时段问候语。"""
    hour = datetime.datetime.now().hour
    if 5 <= hour < 11:
        return "早上好"
    if 11 <= hour < 14:
        return "中午好"
    if 14 <= hour < 18:
        return "下午好"
    if 18 <= hour < 23:
        return "晚上好"
    return "你好"


def build_speech_text(tasks: dict) -> str:
    """把 tasks.md 解析结果压缩成适合朗读的精简稿。

    朗读策略（避免开机念太久）：
        - 开头：时段问候 + 今天日期星期；
        - 进行中：逐条念标题和全部补充说明（进度/卡点），这是最需要听到的；
        - 待办：只念标题，最多 6 条，超出提示看弹窗；
        - 已完成：只念数量，不逐条念；
        - 结尾：提示详细内容看弹窗。
    """
    now = datetime.datetime.now()
    weekday_cn = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"][now.weekday()]
    parts = [f"{_greeting()}，今天是{now.year}年{now.month}月{now.day}日，{weekday_cn}。"]

    doing = tasks.get("doing", [])
    todo = tasks.get("todo", [])
    done = tasks.get("done", [])

    if doing:
        parts.append(f"当前进行中{len(doing)}项。")
        for idx, item in enumerate(doing, start=1):
            parts.append(f"第{idx}项，{item.get('text', '')}。")
            for sub in item.get("sub", []):
                parts.append(f"{sub}。")

    if todo:
        parts.append(f"待办{len(todo)}项。")
        for idx, item in enumerate(todo[:6], start=1):
            parts.append(f"第{idx}项，{item.get('text', '')}。")
        if len(todo) > 6:
            parts.append(f"其余{len(todo) - 6}项，请看弹窗。")

    if done:
        parts.append(f"已完成{len(done)}项。")

    parts.append("详细内容请看弹窗。")
    return "".join(parts)


def speak_worker(text: str, stop_event: threading.Event, state: dict) -> None:
    """在后台线程里用 Windows SAPI 朗读文本。

    - 必须在本线程内 CoInitialize / CoUninitialize（COM 有线程亲和性）；
    - 优先选择中文语音（Microsoft Huihui 等），找不到就用系统默认语音；
    - 异步朗读并每 200ms 检查停止信号，收到信号后用 PurgeBeforeSpeak 立即清空；
    - 任何异常都写入 state["error"]，由主线程的轮询函数提示，不影响文字弹窗。
    """
    try:
        import comtypes.client

        comtypes.CoInitialize()
        try:
            voice = comtypes.client.CreateObject("SAPI.SpVoice")

            # 挑选中文语音；匹配不到就保留默认语音。
            try:
                voices = voice.GetVoices()
                for i in range(voices.Count):
                    token = voices.Item(i)
                    desc = token.GetDescription()
                    if any(k in desc for k in ("Chinese", "中文", "Huihui", "Kangkang",
                                               "Yaoyao", "Xiaoxiao", "Ting-Ting")):
                        voice.Voice = token
                        break
            except Exception:
                pass

            voice.Rate = -1       # 语速略慢（范围 -10~10），听感更稳
            voice.Volume = 100    # 音量 0~100
            state["voice"] = voice

            # SVSFlagsAsync = 1：异步朗读，便于轮询停止。
            voice.Speak(text, 1)
            while not stop_event.is_set():
                if voice.WaitUntilDone(200):
                    break

            if stop_event.is_set():
                # SVSFPurgeBeforeSpeak = 2：清空朗读队列并停止当前发声。
                try:
                    voice.Speak("", 2)
                except Exception:
                    pass
        finally:
            comtypes.CoUninitialize()
    except Exception as exc:
        state["error"] = f"{type(exc).__name__}: {exc}"


# ---------------------------------------------------------------------------
# 弹窗界面
# ---------------------------------------------------------------------------

def build_window(tasks: dict, source_path: Path) -> None:
    """用 tkinter 构建并显示置顶弹窗。"""
    import tkinter as tk
    from tkinter import font as tkfont

    root = tk.Tk()
    root.title("今日工作概览")

    # 窗口尺寸与居中：锚定主显示器工作区，兼容多显示器与缩放，避免跑到副屏。
    win_w, win_h = 760, 620
    center_on_primary(root, win_w, win_h)
    root.minsize(560, 420)

    # 不永久置顶：弹窗只在启动时短暂前置（见下方 root.lift），之后可被其它窗口正常盖住。
    root.attributes("-topmost", False)
    # 窗口背景色，柔和一点，避免纯白刺眼。
    root.configure(bg="#F7F6F3")

    # 字体：优先使用 Windows 自带的微软雅黑，找不到时 tkinter 会回退默认字体。
    try:
        font_title = tkfont.Font(family="Microsoft YaHei UI", size=18, weight="bold")
        font_date = tkfont.Font(family="Microsoft YaHei UI", size=10)
        font_section = tkfont.Font(family="Microsoft YaHei UI", size=13, weight="bold")
        font_item = tkfont.Font(family="Microsoft YaHei UI", size=11)
        font_sub = tkfont.Font(family="Microsoft YaHei UI", size=9)
        font_btn = tkfont.Font(family="Microsoft YaHei UI", size=11, weight="bold")
    except Exception:
        font_title = tkfont.Font(size=18, weight="bold")
        font_date = tkfont.Font(size=10)
        font_section = tkfont.Font(size=13, weight="bold")
        font_item = tkfont.Font(size=11)
        font_sub = tkfont.Font(size=9)
        font_btn = tkfont.Font(size=11, weight="bold")

    # 顶部标题区。
    header = tk.Frame(root, bg="#F7F6F3", padx=22, pady=14)
    header.pack(fill="x")

    today = datetime.date.today()
    weekday_cn = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"][today.weekday()]
    title_label = tk.Label(
        header,
        text=f"今日工作概览  ·  {today.year} 年 {today.month} 月 {today.day} 日 {weekday_cn}",
        font=font_title,
        fg="#1F2933",
        bg="#F7F6F3",
        anchor="w",
    )
    title_label.pack(anchor="w")

    source_label = tk.Label(
        header,
        text=f"数据来源：{source_path}",
        font=font_date,
        fg="#8A94A6",
        bg="#F7F6F3",
        anchor="w",
    )
    source_label.pack(anchor="w", pady=4)

    # 中部可滚动区域：Canvas + 内嵌 Frame，保证条目多时可以滚动。
    container = tk.Frame(root, bg="#F7F6F3")
    container.pack(fill="both", expand=True, padx=18, pady=6)

    canvas = tk.Canvas(container, bg="#F7F6F3", highlightthickness=0)
    scrollbar = tk.Scrollbar(container, orient="vertical", command=canvas.yview)
    canvas.configure(yscrollcommand=scrollbar.set)
    canvas.pack(side="left", fill="both", expand=True)
    scrollbar.pack(side="right", fill="y")

    body = tk.Frame(canvas, bg="#F7F6F3")
    canvas_window = canvas.create_window((0, 0), window=body, anchor="nw")

    # 内容变化时更新滚动区域大小；宽度变化时让内嵌 Frame 跟随 Canvas 宽度。
    def _on_body_configure(_event):
        canvas.configure(scrollregion=canvas.bbox("all"))

    def _on_canvas_configure(event):
        canvas.itemconfigure(canvas_window, width=event.width)

    body.bind("<Configure>", _on_body_configure)
    canvas.bind("<Configure>", _on_canvas_configure)

    # 鼠标滚轮滚动（Windows 下绑定 <MouseWheel>，delta 为 120 的倍数）。
    def _on_mousewheel(event):
        canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")

    canvas.bind_all("<MouseWheel>", _on_mousewheel)

    # 分区展示顺序：进行中 -> 待办 -> 已完成。
    section_titles = [
        ("doing", "进行中"),
        ("todo", "待办"),
        ("done", "已完成"),
    ]

    any_item = False

    for key, title in section_titles:
        items = tasks.get(key, [])

        # 分区标题行：左侧色条 + 标题 + 数量。
        sec_frame = tk.Frame(body, bg="#F7F6F3")
        sec_frame.pack(fill="x", pady=8, padx=4)

        bar = tk.Frame(sec_frame, width=5, height=20, bg=SECTION_COLORS[key])
        bar.pack(side="left", padx=8)

        count_text = f"{title}（{len(items)}）"
        sec_label = tk.Label(
            sec_frame,
            text=count_text,
            font=font_section,
            fg=SECTION_COLORS[key],
            bg="#F7F6F3",
            anchor="w",
        )
        sec_label.pack(side="left")

        if not items:
            empty = tk.Label(
                body,
                text="  暂无条目",
                font=font_sub,
                fg="#9AA5B1",
                bg="#F7F6F3",
                anchor="w",
            )
            empty.pack(fill="x", padx=18, pady=4)
            continue

        any_item = True

        # 逐条渲染任务卡片。
        for idx, item in enumerate(items, start=1):
            card = tk.Frame(body, bg="#FFFFFF", bd=0, highlightthickness=1,
                            highlightbackground="#E4E7EB")
            card.pack(fill="x", padx=6, pady=4)

            # 任务主行：序号 + 勾选符号 + 文本。
            main_row = tk.Frame(card, bg="#FFFFFF")
            main_row.pack(fill="x", padx=12, pady=6)

            if item.get("done"):
                mark = "✓"
                text_color = "#9AA5B1"
            else:
                mark = "•"
                text_color = "#1F2933"

            mark_label = tk.Label(
                main_row,
                text=mark,
                font=font_item,
                fg=SECTION_COLORS[key] if not item.get("done") else "#9AA5B1",
                bg="#FFFFFF",
                width=2,
                anchor="w",
            )
            mark_label.pack(side="left")

            item_label = tk.Label(
                main_row,
                text=item["text"],
                font=font_item,
                fg=text_color,
                bg="#FFFFFF",
                anchor="w",
                justify="left",
                wraplength=win_w - 130,
            )
            item_label.pack(side="left", fill="x", expand=True)

            # 补充说明（进度 / 卡点等），缩进显示为灰色小字。
            for sub in item.get("sub", []):
                sub_label = tk.Label(
                    card,
                    text="↳ " + sub,
                    font=font_sub,
                    fg="#6B7280",
                    bg="#FFFFFF",
                    anchor="w",
                    justify="left",
                    wraplength=win_w - 150,
                )
                sub_label.pack(fill="x", padx=34, pady=8)

    # 如果一个条目都没有，给出提示。
    if not any_item:
        tip = tk.Label(
            body,
            text="还没有任务条目。\n请在 tasks.md 中按 `- [ ] 任务内容` 添加。",
            font=font_item,
            fg="#9AA5B1",
            bg="#F7F6F3",
            justify="center",
        )
        tip.pack(pady=40)

    # 底部按钮区。
    footer = tk.Frame(root, bg="#F7F6F3", padx=22, pady=12)
    footer.pack(fill="x")

    # 语音朗读状态提示（左侧）。
    tts_status = tk.Label(
        footer, text="", font=font_sub, fg="#6B7280", bg="#F7F6F3", anchor="w"
    )
    tts_status.pack(side="left")

    # ---- 语音朗读控制（后台线程 + SAPI，不阻塞界面）----
    tts_state = {"thread": None, "stop": None, "voice": None, "error": None}

    def stop_speech():
        """发出停止信号；朗读线程会自行 purge 并退出。"""
        ev = tts_state.get("stop")
        if ev is not None:
            ev.set()
        tts_state["thread"] = None
        tts_state["stop"] = None

    def poll_tts():
        """主线程轮询朗读线程状态，更新左侧提示文字。"""
        th = tts_state.get("thread")
        if tts_state.get("error"):
            tts_status.config(text="语音朗读失败，请看文字", fg="#B91C1C")
            tts_state["thread"] = None
            return
        if th is None:
            return  # 未启动或已停止，不再轮询
        if not th.is_alive():
            tts_status.config(text="朗读完成", fg="#6B7280")
            tts_state["thread"] = None
            tts_state["stop"] = None
            return
        root.after(500, poll_tts)

    def start_speech():
        """按当前 tasks 内容重新朗读；先停掉上一段。"""
        stop_speech()
        tts_state["error"] = None
        try:
            import comtypes.client  # noqa: F401  仅用于快速判断依赖是否存在
        except Exception as exc:
            tts_status.config(text=f"语音不可用：{exc}", fg="#B91C1C")
            return
        text = build_speech_text(tasks)
        ev = threading.Event()
        tts_state["stop"] = ev
        th = threading.Thread(target=speak_worker, args=(text, ev, tts_state), daemon=True)
        tts_state["thread"] = th
        th.start()
        tts_status.config(text="语音朗读中…", fg="#2F855A")
        root.after(500, poll_tts)

    def close_window():
        stop_speech()
        root.destroy()

    ok_btn = tk.Button(
        footer,
        text="知道了",
        font=font_btn,
        fg="#FFFFFF",
        bg="#2563EB",
        activebackground="#1D4ED8",
        activeforeground="#FFFFFF",
        relief="flat",
        cursor="hand2",
        command=close_window,
        width=14,
        height=1,
    )
    ok_btn.pack(side="right")

    stop_btn = tk.Button(
        footer,
        text="停止朗读",
        font=font_btn,
        fg="#374151",
        bg="#E5E7EB",
        activebackground="#D1D5DB",
        activeforeground="#111827",
        relief="flat",
        cursor="hand2",
        command=stop_speech,
        width=10,
        height=1,
    )
    stop_btn.pack(side="right", padx=(0, 8))

    replay_btn = tk.Button(
        footer,
        text="重播朗读",
        font=font_btn,
        fg="#FFFFFF",
        bg="#0F766E",
        activebackground="#115E59",
        activeforeground="#FFFFFF",
        relief="flat",
        cursor="hand2",
        command=start_speech,
        width=10,
        height=1,
    )
    replay_btn.pack(side="right", padx=(0, 8))

    # 按 Enter / Esc 也可关闭；点右上角 X 同样走 close_window，确保停止朗读。
    root.bind("<Return>", lambda _e: close_window())
    root.bind("<Escape>", lambda _e: close_window())
    root.protocol("WM_DELETE_WINDOW", close_window)

    # 让窗口在最前并获得焦点。
    root.lift()
    root.focus_force()

    # 窗口首次映射后延迟二次/三次校正：多显示器/缩放下 Tk 可能在 map 时把窗口放到副屏。
    root.after(200, lambda: center_on_primary(root, win_w, win_h))
    root.after(800, lambda: center_on_primary(root, win_w, win_h))
    root.after(200, root.lift)

    # 弹窗显示后自动朗读精简摘要（延迟 700ms，等窗口与桌面就绪）。
    root.after(700, start_speech)

    root.mainloop()


def enable_dpi_awareness() -> None:
    """让进程按物理像素感知 DPI，避免多显示器/缩放下面板坐标被系统虚拟化错位。

    仅 Windows 需要；其它系统直接跳过。若 Tk 或系统已设置过，重复调用会抛异常，忽略即可。
    """
    if sys.platform != "win32":
        return
    try:
        import ctypes

        # 2 = PER_MONITOR_AWARE_V2（Win10 1703+）；失败则退回系统级 DPI 感知。
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass


def center_on_primary(root, win_w: int, win_h: int) -> None:
    """把窗口居中到「主显示器」工作区（排除任务栏），而不是虚拟桌面中央。

    多显示器 + 缩放时，Tk 的 screenwidth/geometry 可能把窗口放到副屏；
    这里在窗口创建后用 Win32 工作区坐标 + 本进程内 SetWindowPos 强制校正。
    """
    if sys.platform != "win32":
        # 非 Windows 退回 Tk 自带居中。
        sw = root.winfo_screenwidth()
        sh = root.winfo_screenheight()
        root.geometry(f"{win_w}x{win_h}+{(sw - win_w) // 2}+{(sh - win_h) // 2}")
        return

    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32

    class RECT(ctypes.Structure):
        _fields_ = [
            ("left", ctypes.c_long), ("top", ctypes.c_long),
            ("right", ctypes.c_long), ("bottom", ctypes.c_long),
        ]

    # SPI_GETWORKAREA = 0x0030：取主显示器工作区（已排除任务栏）。
    wa = RECT()
    user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(wa), 0)

    wa_w = wa.right - wa.left
    wa_h = wa.bottom - wa.top

    # 先用预估尺寸给 Tk 一个「带坐标」的 geometry，让 Tk 内部记录位置，
    # 避免 mainloop 首次映射时被 Windows/Tk 的默认位置（可能是副屏）覆盖。
    x0 = wa.left + max(0, (wa_w - win_w) // 2)
    y0 = wa.top + max(0, (wa_h - win_h) // 2)
    root.geometry(f"{win_w}x{win_h}+{x0}+{y0}")
    root.update_idletasks()

    # 读取真实外框（含标题栏/边框），按真实尺寸再居中一次。
    hwnd = wintypes.HWND(root.winfo_id())
    wr = RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(wr))
    w = wr.right - wr.left
    h = wr.bottom - wr.top
    if w <= 0 or h <= 0:
        w, h = win_w, win_h

    x = wa.left + max(0, (wa_w - w) // 2)
    y = wa.top + max(0, (wa_h - h) // 2)

    # 只移动/缩放居中，不改变 Z 序：SWP_NOZORDER=0x0004、SWP_SHOWWINDOW=0x0040。
    # 加 SWP_NOZORDER 后忽略 hWndInsertAfter，避免延迟校正时把窗口反复置顶。
    user32.SetWindowPos(hwnd, 0, x, y, w, h, 0x0004 | 0x0040)


def main() -> int:
    """脚本入口：读取清单 -> 解析 -> 弹窗。"""
    enable_dpi_awareness()
    try:
        tasks = parse_tasks(TASKS_FILE)
        build_window(tasks, TASKS_FILE)
        return 0
    except Exception as exc:  # 弹窗脚本本身不能因为解析问题静默失败
        # 兜底：即使 tkinter 或文件读取出错，也尽量用系统弹窗提示。
        try:
            import tkinter as tk
            from tkinter import messagebox

            err_root = tk.Tk()
            err_root.withdraw()
            messagebox.showerror("今日工作概览启动失败", f"{type(exc).__name__}: {exc}")
            err_root.destroy()
        except Exception:
            print(f"morning_brief 启动失败: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

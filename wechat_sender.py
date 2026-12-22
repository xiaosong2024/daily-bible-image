# -*- coding: utf-8 -*-
"""
微信电脑版图片发送模块（dry-run 优先）

这个文件做什么：
- 通过 Windows GUI 自动化操作电脑版微信；
- 自动找到微信窗口、搜索群、打开群聊；
- 自动点击图片按钮，在系统文件选择框中选择图片；
- 默认只把图片放入微信输入框，不真正发送；
- 只有命令行显式传入 --send 时，才点击发送按钮。

整体流程：
1. 找到并前置微信主窗口；
2. 点击左侧搜索图标，输入群名；
3. 点击 Group Chats 下第一个匹配群；
4. 点击输入框下方图片/文件按钮；
5. 在系统文件选择框粘贴图片路径并打开；
6. dry-run 停在图片预览；--send 才点击 Send。

注意：
- 普通个人微信群没有官方自动发图 API；
- 本模块不是调用微信内部接口，而是模拟鼠标、键盘和剪贴板操作；
- 微信版本、窗口尺寸、锁屏、弹窗、分辨率和缩放比例变化都可能影响稳定性。
"""

# argparse：用来解析命令行参数，例如 --group、--image、--send
import argparse
# ctypes：用来直接调用 Windows 系统 API，例如枚举窗口、前置窗口
import ctypes
# datetime：用来生成日志时间和截图文件名
import datetime
# os：用来处理文件路径、判断文件是否存在、创建目录
import os
# subprocess：用来执行 tasklist 等系统命令，或启动微信
import subprocess
# time：用来等待界面加载、控制点击间隔
import time
# traceback：出错时输出完整异常堆栈，方便排查
import traceback
# wintypes：提供 Windows API 常用类型，例如 HWND、DWORD、LPARAM
from ctypes import wintypes

# ROOT：当前脚本所在目录的绝对路径。
# 这样无论从哪个工作目录运行，日志和截图都会写到项目目录下。
ROOT = os.path.dirname(os.path.abspath(__file__))
# LOG_DIR：日志目录
LOG_DIR = os.path.join(ROOT, "logs")
# SHOT_DIR：截图目录
SHOT_DIR = os.path.join(ROOT, "screenshots")
# DEBUG_SHOT_DIR：鼠标调试截图目录
DEBUG_SHOT_DIR = os.path.join(SHOT_DIR, "debug")
# exist_ok=True 表示目录已存在时不报错
os.makedirs(LOG_DIR, exist_ok=True)
os.makedirs(SHOT_DIR, exist_ok=True)
os.makedirs(DEBUG_SHOT_DIR, exist_ok=True)

# 调试模式全局状态。由 main() 根据命令行参数初始化。
DEBUG_STATE = {
    "enabled": False,
    "step_through": False,
    "overlay": None,
    "step_no": 0,
}

# 微信可执行文件的候选安装路径。
# 不同电脑的安装位置可能不同，所以依次尝试。
WECHAT_EXE_CANDIDATES = [
    r"D:\Weixin\Weixin.exe",
    r"C:\Program Files\Tencent\Weixin\Weixin.exe",
    r"C:\Program Files (x86)\Tencent\Weixin\Weixin.exe",
    r"C:\Program Files\Tencent\WeChat\WeChat.exe",
    r"C:\Program Files (x86)\Tencent\WeChat\WeChat.exe",
]


def log(msg):
    """
    记录一条日志。

    做两件事：
    1. 打印到控制台，方便运行时直接查看；
    2. 追加写入 logs/wechat_sender.log，方便事后排查。

    参数：
        msg: 要记录的文本。
    """
    # 生成带年月日时分秒的时间前缀
    line = f"[{datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] {msg}"
    # flush=True 表示立即输出，避免控制台缓冲导致日志延迟
    print(line, flush=True)
    # 以追加模式打开日志文件；encoding="utf-8" 避免中文乱码
    with open(os.path.join(LOG_DIR, "wechat_sender.log"), "a", encoding="utf-8") as f:
        f.write(line + "\n")


def save_screenshot(name, debug=False):
    """
    保存当前整个屏幕的截图。

    截图不是发送图片所必需的，而是用于：
    - 确认脚本点到了哪里；
    - 查看微信当前界面；
    - 出错时保留现场；
    - 后续人工核对群名和图片预览。

    参数：
        name: 截图名称的一部分，会和时间戳组合成文件名。
        debug: True 时保存到 screenshots/debug，便于和正式截图区分。

    返回：
        成功时返回截图文件路径；失败时返回空字符串。
    """
    try:
        # 延迟导入 pyautogui，因为只有截图时才需要它
        import pyautogui

        target_dir = DEBUG_SHOT_DIR if debug else SHOT_DIR
        os.makedirs(target_dir, exist_ok=True)
        # 文件名格式：年月日_时分秒_自定义名称.png
        path = os.path.join(
            target_dir,
            f"{datetime.datetime.now().strftime('%Y%m%d_%H%M%S')}_{name}.png",
        )
        # 截取当前主屏幕并保存
        pyautogui.screenshot(path)
        log(f"截图已保存: {path}")
        return path
    except Exception as e:
        # 截图失败不应中断主流程，只记录错误
        log(f"截图失败: {e}")
        return ""


class DebugOverlay:
    """
    屏幕顶部的置顶调试浮层。

    用 tkinter 显示当前步骤、目标坐标和动作说明。
    浮层只做提示，不拦截鼠标和键盘，因此不会影响微信自动化。
    """

    def __init__(self):
        import tkinter as tk

        self.root = tk.Tk()
        self.root.title("微信自动化调试")
        self.root.attributes("-topmost", True)
        self.root.overrideredirect(True)
        self.root.configure(bg="#111827")

        # 放在屏幕顶部居中，宽度按屏幕尺寸限制
        screen_w = self.root.winfo_screenwidth()
        width = min(900, max(520, int(screen_w * 0.45)))
        x = max(0, (screen_w - width) // 2)
        self.root.geometry(f"{width}x92+{x}+12")

        self.title_var = tk.StringVar(value="调试模式已开启")
        self.detail_var = tk.StringVar(value="准备开始")
        self.coord_var = tk.StringVar(value="")

        title_label = tk.Label(
            self.root,
            textvariable=self.title_var,
            bg="#111827",
            fg="#fde68a",
            font=("Microsoft YaHei UI", 13, "bold"),
            anchor="w",
        )
        title_label.pack(fill="x", padx=14, pady=(8, 2))

        detail_label = tk.Label(
            self.root,
            textvariable=self.detail_var,
            bg="#111827",
            fg="#f9fafb",
            font=("Microsoft YaHei UI", 10),
            anchor="w",
            wraplength=width - 28,
        )
        detail_label.pack(fill="x", padx=14)

        coord_label = tk.Label(
            self.root,
            textvariable=self.coord_var,
            bg="#111827",
            fg="#93c5fd",
            font=("Consolas", 10),
            anchor="w",
        )
        coord_label.pack(fill="x", padx=14, pady=(2, 6))

        # 先刷新一次，避免窗口创建后不显示
        self.root.update_idletasks()
        self.root.update()
        self._enable_click_through()

    def _enable_click_through(self):
        """让浮层鼠标/键盘事件穿透到下层窗口，避免挡住微信操作。"""
        if os.name != "nt":
            return
        try:
            import ctypes

            user32 = ctypes.windll.user32
            hwnd = user32.GetParent(self.root.winfo_id()) or self.root.winfo_id()
            GWL_EXSTYLE = -20
            WS_EX_LAYERED = 0x00080000
            WS_EX_TRANSPARENT = 0x00000020
            WS_EX_NOACTIVATE = 0x08000000
            style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
            user32.SetWindowLongW(
                hwnd,
                GWL_EXSTYLE,
                style | WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_NOACTIVATE,
            )
        except Exception as exc:
            log(f"调试浮层点击穿透设置失败: {exc}")

    def update(self, title, detail="", coord=""):
        """更新浮层文字并立即刷新界面。"""
        self.title_var.set(title)
        self.detail_var.set(detail)
        self.coord_var.set(coord)
        self.root.update_idletasks()
        self.root.update()

    def close(self):
        """关闭浮层。"""
        try:
            self.root.destroy()
        except Exception:
            pass


def debug_step(title, detail="", coord=""):
    """
    推进一个调试步骤：更新浮层、写日志、可选暂停。

    参数：
        title: 步骤名称，例如“准备点击搜索框”。
        detail: 正在做什么的说明。
        coord: 目标坐标或窗口信息。
    """
    if not DEBUG_STATE["enabled"]:
        return

    DEBUG_STATE["step_no"] += 1
    step_no = DEBUG_STATE["step_no"]
    full_title = f"步骤 {step_no:02d}：{title}"
    log(f"[DEBUG] {full_title} | {detail} | {coord}")

    overlay = DEBUG_STATE.get("overlay")
    if overlay is not None:
        overlay.update(full_title, detail, coord)

    # 每一步都保存现场，方便事后核对鼠标落点
    safe_name = "".join(ch if ch.isalnum() or ch in ("_", "-") else "_" for ch in title)
    save_screenshot(f"step_{step_no:02d}_{safe_name}", debug=True)

    if DEBUG_STATE["step_through"]:
        input(f"[DEBUG] {full_title} 已准备好，按回车继续；Ctrl+C 中止... ")


def debug_pause(seconds=0.8):
    """调试模式下在动作之间短暂停顿，让鼠标移动和界面变化可见。"""
    if DEBUG_STATE["enabled"]:
        time.sleep(seconds)


def debug_move_mouse(x, y, duration=0.65):
    """
    调试模式下慢速移动鼠标到目标点；非调试模式直接返回。

    返回：
        实际移动到的坐标。
    """
    import pyautogui

    x, y = int(x), int(y)
    if DEBUG_STATE["enabled"]:
        pyautogui.moveTo(x, y, duration=duration)
        # 给浮层和屏幕刷新一点时间
        time.sleep(0.12)
    return x, y


def debug_mark_point(x, y, label=""):
    """
    在当前屏幕截图上画红圈和十字标记，并保存到 debug 目录。

    注意：标记只画在截图文件上，不会在真实桌面持续显示；
    实时位置由鼠标移动和顶部浮层共同展示。
    """
    if not DEBUG_STATE["enabled"]:
        return

    try:
        import pyautogui
        from PIL import Image, ImageDraw, ImageFont

        x, y = int(x), int(y)
        shot_path = os.path.join(
            DEBUG_SHOT_DIR,
            f"{datetime.datetime.now().strftime('%Y%m%d_%H%M%S')}_mark_{x}_{y}.png",
        )
        pyautogui.screenshot(shot_path)
        image = Image.open(shot_path).convert("RGB")
        draw = ImageDraw.Draw(image)

        radius = 18
        draw.ellipse((x - radius, y - radius, x + radius, y + radius), outline=(255, 0, 0), width=4)
        draw.line((x - 30, y, x + 30, y), fill=(255, 0, 0), width=3)
        draw.line((x, y - 30, x, y + 30), fill=(255, 0, 0), width=3)

        text = label or f"({x}, {y})"
        try:
            font = ImageFont.truetype("C:\\Windows\\Fonts\\msyh.ttc", 20)
        except Exception:
            font = ImageFont.load_default()

        text_x = min(x + 24, max(0, image.width - 360))
        text_y = max(0, y - 44)
        draw.rectangle((text_x - 8, text_y - 6, text_x + 350, text_y + 30), fill=(0, 0, 0))
        draw.text((text_x, text_y), text, fill=(255, 255, 0), font=font)
        image.save(shot_path)
        log(f"[DEBUG] 目标点标记截图: {shot_path}")
    except Exception as e:
        log(f"[DEBUG] 绘制目标点标记失败: {e}")


def debug_click(x, y, name):
    """
    调试模式下先移动、画点、停顿，再执行真实点击。

    非调试模式保持原有 pyautogui.click 行为。
    """
    import pyautogui

    x, y = debug_move_mouse(x, y)
    if DEBUG_STATE["enabled"]:
        debug_mark_point(x, y, name)
        debug_step(f"点击 {name}", "鼠标已移动到目标位置，准备点击", f"x={x}, y={y}")
        time.sleep(0.35)
    pyautogui.click(x, y)
    debug_pause(0.35)


def import_dependencies():
    """
    检查运行所需的第三方 Python 库是否已经安装。

    检查对象：
    - uiautomation：查找和操作 Windows 窗口控件；
    - pyautogui：模拟鼠标点击、键盘按键和截图；
    - pyperclip：读写系统剪贴板；
    - PIL：图片处理依赖，当前主要用于环境完整性检查。

    如果缺少库，就抛出 RuntimeError，并给出 pip 安装命令。
    """
    # 每个元组是：导入名、pip 包名。
    # 注意：PIL 的 pip 包名是 pillow，不是 PIL。
    missing = []
    for module_name, package_name in [
        ("uiautomation", "uiautomation"),
        ("pyautogui", "pyautogui"),
        ("pyperclip", "pyperclip"),
        ("PIL", "pillow"),
    ]:
        try:
            # __import__ 会尝试动态导入模块；导入成功说明依赖存在
            __import__(module_name)
        except ImportError:
            # 导入失败时记录对应的 pip 包名
            missing.append(package_name)

    if missing:
        # 抛出明确错误，提示用户安装缺失依赖
        raise RuntimeError(
            "缺少 Python 库，请先在项目目录执行：\n"
            f"python -m pip install {' '.join(missing)}"
        )


def rect_value(value):
    """
    兼容 UIA 矩形属性的两种返回形式。

    有些 uiautomation 版本中，BoundingRectangle 是属性；
    有些版本中它是方法，需要调用后才能得到矩形对象。

    参数：
        value: 可能是普通值，也可能是可调用对象。

    返回：
        如果 value 可调用，就调用它并返回结果；否则原样返回。
    """
    return value() if callable(value) else value


def get_window_rect(window):
    """
    获取 UIA 窗口对象的位置和尺寸。

    参数：
        window: uiautomation 找到的窗口控件。

    返回：
        一个包含 left、top、width、height、right、bottom 的矩形对象。
    """
    # BoundingRectangle 可能是属性，也可能是方法
    rect = window.BoundingRectangle
    if callable(rect):
        rect = rect()

    # 矩形内部的 left/top/width/height 也可能是方法或属性，统一兼容
    rect.left = rect_value(getattr(rect, "left"))
    rect.top = rect_value(getattr(rect, "top"))
    rect.width = rect_value(getattr(rect, "width"))
    rect.height = rect_value(getattr(rect, "height"))

    # right 和 bottom 不是 UIA 原始字段，这里计算出来，方便日志和坐标换算
    rect.right = rect.left + rect.width
    rect.bottom = rect.top + rect.height
    return rect


def find_wechat_window():
    """
    在 Windows 顶层窗口中查找电脑版微信主窗口。

    查找依据：
    - 窗口名称是 Weixin、微信、WeChat；
    - 窗口名称包含“微信”或“WeChat”；
    - 窗口类名是当前微信 Qt 界面的类名 Qt51514QWindowIcon。

    找到多个候选窗口时，优先选择：
    1. 可见且尺寸足够大的窗口；
    2. 名称最像微信主窗口的窗口；
    3. 面积最大的窗口。

    返回：
        找到的 UIA 窗口控件；找不到返回 None。
    """
    import uiautomation as auto

    # candidates 保存所有疑似微信窗口
    candidates = []

    # GetRootControl() 表示桌面根节点，GetChildren() 得到所有顶层窗口
    for control in auto.GetRootControl().GetChildren():
        try:
            name = control.Name or ""
            class_name = control.ClassName or ""

            # 满足任意一个条件，就认为可能是微信窗口
            # 排除本脚本自己的调试浮层，避免它被误判成微信主窗口
            if name == "微信自动化调试" or class_name == "TkTopLevel":
                continue

            if (
                name in ("Weixin", "微信", "WeChat")
                or "微信" in name
                or "WeChat" in name
                or class_name == "Qt51514QWindowIcon"
            ):
                candidates.append(control)
        except Exception:
            # 某些窗口可能已经关闭或无权限读取，跳过即可
            continue

    if not candidates:
        return None

    def score(control):
        """
        给候选窗口打分，分数越小越优先。

        排序规则：
        - 可见大窗口优先；
        - 主窗口名称优先；
        - 面积更大的窗口优先。
        """
        try:
            rect = get_window_rect(control)
            # 面积用于判断是不是主窗口，避免选到很小的弹窗
            area = max(0, rect.width) * max(0, rect.height)
            # 宽高都大于 200 像素，粗略认为是可见主窗口
            visible = rect.width > 200 and rect.height > 200
        except Exception:
            area = 0
            visible = False

        name = control.Name or ""
        # 排序元组：
        # 第 1 项：0 表示可见，1 表示不可见；
        # 第 2 项：0 表示标准主窗口名，1 表示其他名称；
        # 第 3 项：负面积，面积越大越靠前。
        return (0 if visible else 1, 0 if name in ("Weixin", "微信", "WeChat") else 1, -area)

    # 按分数升序排列，取第一个作为最可能的微信主窗口
    candidates.sort(key=score)
    return candidates[0]


def list_wechat_hwnds():
    """
    用 Win32 API 枚举所有属于 Weixin.exe 进程的顶层窗口句柄。

    为什么需要它：
    - uiautomation 有时找不到最小化到托盘的微信窗口；
    - 有时 UIA 控件可见性不稳定；
    - 这时可以通过进程 ID 和 Win32 窗口枚举兜底。

    返回：
        列表，每项为 (hwnd, pid, title, class_name)。
    """
    user32 = ctypes.windll.user32

    # pids 保存所有 Weixin.exe 的进程 ID
    pids = set()

    try:
        # 执行 tasklist，只查询 Weixin.exe，输出 CSV 格式
        out = subprocess.run(
            ["tasklist", "/FI", "IMAGENAME eq Weixin.exe", "/FO", "CSV", "/NH"],
            capture_output=True,
            text=True,
            encoding="gbk",
            errors="replace",
            timeout=20,
        ).stdout

        # 解析 CSV 行，例如："Weixin.exe","12345","Console","1","123,456 K"
        for line in out.splitlines():
            parts = line.split('","')
            if len(parts) >= 2:
                try:
                    # 第 2 列是 PID，去掉首尾引号后转整数
                    pids.add(int(parts[1].strip('"')))
                except ValueError:
                    pass
    except Exception:
        # tasklist 失败时不直接退出，后面仍可尝试枚举窗口
        pass

    # hwnds 保存匹配到的窗口信息
    hwnds = []

    # 定义 Win32 枚举窗口回调函数类型
    EnumWindowsProc = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)

    def callback(hwnd, lparam):
        """
        EnumWindows 对每个顶层窗口调用一次这个回调。

        如果窗口所属进程在 pids 中，就读取窗口标题和类名并加入结果。
        """
        pid = wintypes.DWORD()
        # 获取窗口所属进程 ID
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))

        if pid.value in pids:
            # 创建缓冲区接收窗口标题和类名
            title = ctypes.create_unicode_buffer(256)
            cls = ctypes.create_unicode_buffer(256)
            user32.GetWindowTextW(hwnd, title, 256)
            user32.GetClassNameW(hwnd, cls, 256)
            hwnds.append((hwnd, pid.value, title.value, cls.value))

        # 返回 True 表示继续枚举下一个窗口
        return True

    # 开始枚举所有顶层窗口
    user32.EnumWindows(EnumWindowsProc(callback), 0)
    return hwnds


def force_foreground(hwnd):
    """
    把指定窗口恢复并强制提到最前面。

    参数：
        hwnd: Windows 窗口句柄。

    步骤：
    1. ShowWindow 使用 SW_RESTORE 恢复最小化窗口；
    2. 模拟一次 Alt 按下和释放，绕过部分 Windows 前台窗口限制；
    3. 用 AttachThreadInput 共享输入队列后再 SetForegroundWindow，
       这是绕过 Windows 前台锁定最可靠的方式之一；
    4. SwitchToThisWindow 兜底激活；
    5. 等待界面稳定。
    """
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32

    # 调试浮层是置顶窗口；激活微信前临时取消置顶，避免它干扰前台切换。
    overlay = DEBUG_STATE.get("overlay")
    overlay_hwnd = None
    if overlay is not None:
        try:
            overlay_hwnd = overlay.root.winfo_id()
            overlay.root.attributes("-topmost", False)
            overlay.root.update_idletasks()
        except Exception:
            overlay_hwnd = None

    # 9 对应 SW_RESTORE：恢复最小化或最大化的窗口
    user32.ShowWindow(hwnd, 9)
    time.sleep(0.3)

    # 某些 Windows 版本需要先模拟一次 Alt 才能成功 SetForegroundWindow。
    # 0x12 是 VK_MENU，即 Alt 键；0 表示按下，2 表示释放。
    user32.keybd_event(0x12, 0, 0, 0)
    user32.keybd_event(0x12, 0, 2, 0)

    # 用 AttachThreadInput 把当前线程附加到前台线程和目标线程，
    # 再调用 SetForegroundWindow，可显著提高置前成功率。
    attached = False
    fg_tid = target_tid = None
    cur_tid = kernel32.GetCurrentThreadId()
    try:
        fg_hwnd = user32.GetForegroundWindow()
        fg_tid = user32.GetWindowThreadProcessId(fg_hwnd, None)
        target_tid = user32.GetWindowThreadProcessId(hwnd, None)
        if fg_tid and target_tid and fg_tid != target_tid:
            user32.AttachThreadInput(cur_tid, fg_tid, True)
            user32.AttachThreadInput(cur_tid, target_tid, True)
            attached = True
        # 将目标窗口设置为前台窗口
        user32.SetForegroundWindow(hwnd)
    except Exception as e:
        log(f"AttachThreadInput 前置失败，回退直接 SetForegroundWindow: {e}")
        try:
            user32.SetForegroundWindow(hwnd)
        except Exception:
            pass
    finally:
        if attached:
            try:
                user32.AttachThreadInput(cur_tid, target_tid, False)
                user32.AttachThreadInput(cur_tid, fg_tid, False)
            except Exception:
                pass

    # SwitchToThisWindow 是长期可用的激活 API，作为最后兜底（bAltTab=True）
    try:
        user32.SwitchToThisWindow(hwnd, True)
    except Exception:
        pass

    time.sleep(0.8)

    # 微信已经前置后，再恢复提示浮层置顶；浮层仍保持点击穿透，不拦截鼠标。
    if overlay is not None:
        try:
            overlay.root.attributes("-topmost", True)
            overlay.root.update_idletasks()
        except Exception:
            pass


def find_wechat_hwnd_from_process():
    """
    用 Win32 枚举 Weixin.exe 的顶层窗口，优先返回可见、尺寸正常的主窗口句柄。

    与 UIA 相比，Win32 对最小化到托盘、隐藏但仍存在的窗口更稳定。
    返回：
        (hwnd, pid, title, class_name)；找不到返回 None。
    """
    hwnds = list_wechat_hwnds()
    if not hwnds:
        return None

    user32 = ctypes.windll.user32
    candidates = []
    for hwnd, pid, title, cls in hwnds:
        try:
            visible = bool(user32.IsWindowVisible(hwnd))
            rect = wintypes.RECT()
            user32.GetWindowRect(hwnd, ctypes.byref(rect))
            width = rect.right - rect.left
            height = rect.bottom - rect.top
            area = max(0, width) * max(0, height)
        except Exception:
            visible = False
            width = height = 0
            area = 0

        is_main_title = title in ("Weixin", "微信", "WeChat")
        is_qt_main = cls == "Qt51514QWindowIcon"
        # 主窗口优先：可见、标准标题/Qt 类名、面积大
        score = (
            0 if visible else 1,
            0 if (is_main_title or is_qt_main) else 1,
            -area,
        )
        candidates.append((score, hwnd, pid, title, cls, width, height))

    candidates.sort(key=lambda item: item[0])
    _, hwnd, pid, title, cls, width, height = candidates[0]
    log(f"Win32 找到微信窗口: hwnd={hwnd}, pid={pid}, title={title!r}, class={cls!r}, size={width}x{height}")
    return hwnd, pid, title, cls


def wechat_process_exists():
    """判断 Weixin.exe 进程是否存在。"""
    try:
        out = subprocess.run(
            ["tasklist", "/FI", "IMAGENAME eq Weixin.exe", "/FO", "CSV", "/NH"],
            capture_output=True,
            text=True,
            encoding="gbk",
            errors="replace",
            timeout=20,
        ).stdout
        return "Weixin.exe" in out
    except Exception as e:
        log(f"检查微信进程失败: {e}")
        return False


def ensure_wechat_running():
    """
    确保微信已经在运行；优先复用现有进程和窗口，只有未运行时才启动。

    返回：
        微信主窗口 UIA 控件；如果最终仍找不到，返回 None。
    """
    # 1) 先尝试 UIA 查找已有微信窗口
    window = find_wechat_window()
    if window is not None:
        log("复用 UIA 已识别的微信窗口，不重新启动微信。")
        return window

    # 2) UIA 找不到时，用 Win32 枚举进程窗口；若存在，恢复并交给 UIA 重新绑定
    existing = find_wechat_hwnd_from_process()
    if existing is not None:
        hwnd, pid, title, cls = existing
        log("UIA 未识别到微信窗口，但 Win32 发现微信进程/窗口，尝试恢复现有窗口。")
        try:
            force_foreground(hwnd)
        except Exception as e:
            log(f"恢复现有微信窗口失败: {e}")
        time.sleep(1.0)
        window = find_wechat_window()
        if window is not None:
            return window

        # UIA 仍无法绑定，但 Win32 句柄可用；返回一个轻量包装对象供后续前置使用
        class Win32WechatWindow:
            def __init__(self, hwnd, title, class_name):
                self.NativeWindowHandle = hwnd
                self.Name = title
                self.ClassName = class_name

            def BoundingRectangle(self):
                rect = wintypes.RECT()
                ctypes.windll.user32.GetWindowRect(hwnd, ctypes.byref(rect))

                class R:
                    pass

                r = R()
                r.left = rect.left
                r.top = rect.top
                r.right = rect.right
                r.bottom = rect.bottom
                r.width = rect.right - rect.left
                r.height = rect.bottom - rect.top
                return r

        return Win32WechatWindow(hwnd, title, cls)

    # 3) 进程存在但没有顶层窗口：不启动新实例，只提示手动打开/恢复托盘窗口
    if wechat_process_exists():
        log("检测到 Weixin.exe 进程存在，但没有可操作的顶层窗口；请从托盘或任务栏打开微信主窗口。")
        return None

    # 4) 进程确实不存在时，才按候选路径启动微信
    for exe in WECHAT_EXE_CANDIDATES:
        if os.path.isfile(exe):
            log(f"未检测到微信进程，启动微信: {exe}")
            # Popen 启动程序，不阻塞当前脚本
            subprocess.Popen([exe])
            # 等待微信启动和窗口出现
            time.sleep(5)
            break
    else:
        # 所有候选路径都不存在时，尝试通过系统文件关联启动
        log("未找到微信安装路径，尝试通过系统启动命令唤起。")
        try:
            os.startfile("Weixin.exe")
            time.sleep(5)
        except Exception as e:
            log(f"唤起微信失败: {e}")

    # 启动后再次查找窗口
    return find_wechat_window()


def activate_wechat():
    """
    激活微信主窗口，并处理可能出现的登录确认弹窗。

    返回：
        激活后的微信窗口控件。

    异常：
        如果找不到微信窗口，抛出 RuntimeError，提示手动登录或打开微信。
    """
    # 先确保微信进程和窗口存在
    window = ensure_wechat_running()
    if window is None:
        raise RuntimeError("未找到电脑版微信窗口，请先手动登录并打开微信。")

    # 优先用窗口句柄前置；UIA 窗口和 Win32 兜底对象都有 NativeWindowHandle
    try:
        hwnd = getattr(window, "NativeWindowHandle", None)
        if hwnd:
            force_foreground(hwnd)
        else:
            raise RuntimeError("微信窗口对象没有 NativeWindowHandle")
    except Exception as e:
        log(f"前置微信窗口失败，尝试 Win32: {e}")

        # 遍历 Weixin.exe 的所有顶层窗口，找主窗口标题或 Qt 类名
        existing = find_wechat_hwnd_from_process()
        if existing is not None:
            hwnd, pid, title, cls = existing
            force_foreground(hwnd)

    # 等待窗口前置动画和界面响应
    time.sleep(1.0)
    save_screenshot("wechat_activated")

    # 如果出现“Enter Weixin”登录确认页，点击绿色按钮。
    handle_login_confirm()

    # 登录弹窗处理后，窗口对象可能发生变化，重新查找一次
    window = find_wechat_window() or window
    log(f"已激活微信窗口: {window.Name if window else 'unknown'}")
    return window


def detect_blocking_dialog():
    """
    检测微信登录页或提示弹窗。

    返回：
        - "tip"：检测到提示框；
        - "login"：检测到扫码/登录确认页；
        - None：没有检测到阻断弹窗，认为主界面正常。
    """
    import uiautomation as auto

    # 遍历桌面顶层窗口
    for control in auto.GetRootControl().GetChildren():
        try:
            name = control.Name or ""
            class_name = control.ClassName or ""

            # 微信提示框标题通常是 Tip，或包含账号已登录提示
            if name == "Tip" or "This account is logged in" in name:
                return "tip"

            # 主窗口和登录页可能同名，都使用 Qt 类名。
            # 这里通过窗口尺寸粗略区分：登录页通常是较小的居中窗口。
            if name == "Weixin" and class_name == "Qt51514QWindowIcon":
                rect = get_window_rect(control)
                if rect.width < 700 and rect.height < 800:
                    return "login"
        except Exception:
            continue

    return None


def handle_login_confirm():
    """
    处理会阻断自动化流程的微信弹窗。

    处理策略：
    - 普通提示框：尝试点击屏幕中部的 OK 按钮；
    - 扫码/登录确认页：不自动登录，直接停止并提示人工处理。
    """
    blocking = detect_blocking_dialog()

    if blocking == "tip":
        # 提示框的 OK 按钮位于弹窗中部，按屏幕比例点击。
        import pyautogui

        size = pyautogui.size()
        pyautogui.click(int(size.width * 0.50), int(size.height * 0.56))
        time.sleep(1.5)
        save_screenshot("tip_closed")

        # 关闭后再次检测，确认是否还有其他弹窗
        blocking = detect_blocking_dialog()

    if blocking == "login":
        # 登录页涉及账号安全和扫码确认，脚本不尝试绕过
        save_screenshot("login_required")
        raise RuntimeError("微信处于扫码/登录确认页，请先手动登录后再运行脚本。")


def describe_wechat_windows():
    """
    列出当前所有疑似微信顶层窗口的标题、类名、句柄和矩形。

    用于调试：UIA 有时会选中隐藏窗口、托盘窗口或尺寸异常的辅助窗口，
    导致按比例算出的坐标落在屏幕顶部。
    """
    import uiautomation as auto

    rows = []
    for control in auto.GetRootControl().GetChildren():
        try:
            name = control.Name or ""
            class_name = control.ClassName or ""
            # 排除调试浮层本身
            if name == "微信自动化调试" or class_name == "TkTopLevel":
                continue

            if (
                name in ("Weixin", "微信", "WeChat")
                or "微信" in name
                or "WeChat" in name
                or class_name == "Qt51514QWindowIcon"
            ):
                rect = get_window_rect(control)
                hwnd = getattr(control, "NativeWindowHandle", None)
                rows.append(
                    {
                        "hwnd": hwnd,
                        "name": name,
                        "class": class_name,
                        "rect": (rect.left, rect.top, rect.right, rect.bottom),
                        "size": (rect.width, rect.height),
                    }
                )
        except Exception:
            continue
    return rows


def validate_wechat_window(window, action_name="操作"):
    """
    校验微信窗口矩形是否适合 GUI 自动化。

    正常主窗口通常应明显大于 400x500；如果只拿到 92 像素高的异常窗口，
    继续按比例点击会点到屏幕顶部。调试模式下直接抛出明确错误，避免误操作。
    """
    if window is None:
        raise RuntimeError(f"{action_name}前未找到微信窗口。")

    rect = get_window_rect(window)
    window_name = getattr(window, "Name", "") or ""
    window_class = getattr(window, "ClassName", "") or ""
    is_real_wechat = (
        window_class == "Qt51514QWindowIcon"
        or window_name in ("Weixin", "微信", "WeChat")
        or "微信" in window_name
        or "WeChat" in window_name
    )
    if not is_real_wechat or rect.width < 400 or rect.height < 500:
        rows = describe_wechat_windows()
        details = "\n".join(
            f"hwnd={r['hwnd']}, title={r['name']!r}, class={r['class']!r}, "
            f"rect={r['rect']}, size={r['size']}"
            for r in rows
        )
        save_screenshot("wechat_window_invalid", debug=DEBUG_STATE["enabled"])
        raise RuntimeError(
            f"{action_name}前选中的微信窗口尺寸异常: "
            f"size=({rect.width}, {rect.height}), rect=({rect.left},{rect.top},{rect.right},{rect.bottom})。"
            f"可能选中了隐藏/辅助窗口。候选窗口:\n{details}"
        )


def click_relative(window, rx, ry, name):
    """
    按窗口比例计算坐标并模拟鼠标点击。

    参数：
        window: 微信窗口 UIA 控件；
        rx: 横向比例，范围 0~1，0 是窗口左边，1 是右边；
        ry: 纵向比例，范围 0~1，0 是窗口顶部，1 是底部；
        name: 点击位置名称，用于日志和排查。

    返回：
        实际点击的屏幕坐标 (x, y)。

    示例：
        rx=0.255, ry=0.075 表示点击窗口宽度 25.5%、高度 7.5% 的位置。
    """
    import pyautogui

    # 点击前校验窗口尺寸，避免选中隐藏/辅助窗口后点到屏幕顶部
    validate_wechat_window(window, name)

    # 获取窗口在屏幕上的位置和大小
    rect = get_window_rect(window)

    # 按比例换算成屏幕绝对坐标
    x = int(rect.left + rect.width * rx)
    y = int(rect.top + rect.height * ry)

    # 调试模式会先慢速移动、画目标点并显示浮层；普通模式直接点击
    debug_click(x, y, name)

    # 等待微信界面响应
    time.sleep(0.8)

    # 记录点击坐标和窗口矩形，方便核对是否点偏
    log(
        f"点击{name}: x={x}, y={y}, "
        f"window=({rect.left},{rect.top},{rect.right},{rect.bottom})"
    )
    return x, y


def search_group(group_name):
    """
    在微信中搜索并尝试打开目标群聊。

    步骤：
    1. 激活微信窗口；
    2. 点击左上角搜索图标；
    3. 把群名复制到剪贴板并粘贴到搜索框；
    4. 等待搜索结果；
    5. 点击第一个群搜索结果；
    6. 截图保存打开群聊后的界面。

    参数：
        group_name: 目标群聊准确名称。
    """
    import pyperclip

    # 先确保微信在前台
    window = activate_wechat()
    validate_wechat_window(window, "搜索群")
    debug_step("搜索目标群", f"目标群名：{group_name}", "准备点击微信搜索图标")

    # 已验证：当前微信版本搜索图标在主窗口左上约 0.255, 0.075。
    click_relative(window, 0.255, 0.075, "搜索图标")
    time.sleep(1.0)

    # 把群名放入系统剪贴板
    pyperclip.copy(group_name)
    debug_step("粘贴群名到搜索框", f"剪贴板内容：{group_name}", "准备执行 Ctrl+V")

    # 导入 pyautogui，用于模拟 Ctrl+V
    import pyautogui

    # 在搜索框中粘贴群名
    pyautogui.hotkey("ctrl", "v")
    time.sleep(1.8)
    save_screenshot("after_search", debug=True)
    debug_step("检查搜索结果", "请确认搜索框中是目标群名，且结果列表已出现", "截图：after_search")

    # 已验证：Group Chats 第一个结果约在搜索面板 0.36, 0.198。
    debug_step("点击第一个搜索结果", "如果第一个结果不是目标群，不要继续发送", "准备点击搜索结果")
    click_relative(window, 0.36, 0.198, "第一个群搜索结果")
    time.sleep(2.2)
    save_screenshot("after_open_group", debug=True)

    # Qt 窗口 UIA 文本不可靠，这里用截图和后续文件对话框作为实际校验。
    log(f"已尝试打开群聊: {group_name}")
    debug_step("群聊打开动作完成", "请人工确认当前聊天窗口标题是否为目标群", f"group={group_name}")


def click_image_button(window):
    """
    点击微信聊天输入框下方的图片/文件按钮。

    参数：
        window: 微信主窗口控件。
    """
    # 已验证：输入框下方文件夹/图片按钮约在窗口 0.323, 0.932。
    click_relative(window, 0.323, 0.932, "图片/文件按钮")
    time.sleep(1.8)
    save_screenshot("after_click_image_button")


def find_file_dialog():
    """
    查找微信弹出的 Windows 标准文件选择对话框。

    查找方式：
    1. 先用 uiautomation 遍历顶层窗口，匹配标题或对话框类名；
    2. 如果 UIA 没找到，再用 Win32 EnumWindows 枚举窗口兜底。

    返回：
        找到的文件对话框 UIA 控件；找不到返回 None。
    """
    import uiautomation as auto

    # 先尝试 UIA 顶层窗口。
    for control in auto.GetRootControl().GetChildren():
        try:
            name = control.Name or ""
            class_name = control.ClassName or ""

            # 匹配英文 Select File、中文“选择文件”，
            # 或标准 Windows 对话框类 #32770 且标题包含“打开/Open”
            if "Select File" in name or "选择文件" in name or (
                class_name == "#32770" and ("打开" in name or "Open" in name)
            ):
                return control
        except Exception:
            pass

    # 兜底：用 Win32 枚举顶层窗口，再把匹配 HWND 包装成 UIA 控件。
    try:
        user32 = ctypes.windll.user32
        found_hwnd = []

        # 定义窗口枚举回调类型
        EnumWindowsProc = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)

        def callback(hwnd, lparam):
            """枚举每个顶层窗口，标题匹配文件选择框时记录句柄。"""
            title = ctypes.create_unicode_buffer(256)
            cls = ctypes.create_unicode_buffer(256)
            user32.GetWindowTextW(hwnd, title, 256)
            user32.GetClassNameW(hwnd, cls, 256)

            if "Select File" in title.value or "选择文件" in title.value:
                found_hwnd.append(hwnd)
            return True

        user32.EnumWindows(EnumWindowsProc(callback), 0)

        # 找到句柄后，用 ControlFromHandle 转成 uiautomation 控件
        if found_hwnd:
            return auto.ControlFromHandle(found_hwnd[0])
    except Exception as e:
        log(f"Win32 查找文件对话框失败: {e}")

    return None


def wait_file_dialog(timeout=8.0):
    """
    等待文件选择对话框出现。

    参数：
        timeout: 最长等待秒数，默认 8 秒。

    返回：
        文件对话框控件。

    异常：
        超时仍未找到时截图并抛出 RuntimeError。
    """
    # deadline 是等待结束的时间戳
    deadline = time.time() + timeout

    # 在超时前反复查找
    while time.time() < deadline:
        dialog = find_file_dialog()
        if dialog is not None:
            log(f"已检测到文件选择对话框: {dialog.Name}")
            return dialog
        # 每 0.3 秒检查一次，避免高频占用 CPU
        time.sleep(0.3)

    # 超时后保存现场截图，便于判断按钮是否点错
    save_screenshot("file_dialog_not_found")
    raise RuntimeError("点击图片按钮后未检测到文件选择对话框")


def set_clipboard_file(image_path):
    """
    把一个本地文件以 CF_HDROP 格式放进 Windows 剪贴板。

    作用等价于：在资源管理器里选中图片文件按 Ctrl+C。
    之后在微信输入框按 Ctrl+V，微信会像粘贴资源管理器文件一样插入图片。

    为什么不用 pyperclip：
    - pyperclip 主要处理文本，不能直接复制“文件对象”；
    - 这里用 ctypes 直接调用 Win32 剪贴板 API，无需额外安装 pywin32。

    参数：
        image_path: 图片文件的绝对路径。
    """
    # CF_HDROP 是 Windows 剪贴板里“文件列表”的格式编号
    CF_HDROP = 15
    # GMEM_MOVEABLE：分配可移动的全局内存，剪贴板要求内存可移动
    GMEM_MOVEABLE = 0x0002

    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32

    # 显式声明返回值类型，避免 64 位 Python 下句柄被截断（当前虽为 32 位，仍写稳）
    kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
    kernel32.GlobalLock.restype = wintypes.LPVOID
    user32.SetClipboardData.restype = wintypes.HANDLE

    # 统一成绝对路径，避免相对路径在剪贴板里无法被微信解析
    abs_path = os.path.abspath(image_path)

    # ---- 构造 DROPFILES 结构 + 双 \0 结尾的宽字符文件列表 ----
    # DROPFILES 结构共 5 个 DWORD（20 字节）：
    #   pFiles(到文件列表的偏移)、pt.x、pt.y、fNC、fWide(1=Unicode)
    dropfiles = (ctypes.c_uint32 * 5)()
    dropfiles[0] = 20   # pFiles：文件列表紧跟在 20 字节结构之后
    dropfiles[1] = 0    # pt.x
    dropfiles[2] = 0    # pt.y
    dropfiles[3] = 0    # fNC：不使用非客户区坐标
    dropfiles[4] = 1    # fWide：文件路径使用 UTF-16 宽字符

    # 文件列表：每个路径以 \0 结尾，整个列表末尾再补一个 \0
    path_bytes = abs_path.encode("utf-16-le") + b"\x00\x00" + b"\x00\x00"
    blob = bytes(dropfiles) + path_bytes

    # 分配全局内存并把数据拷进去
    h_global = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(blob))
    if not h_global:
        raise ctypes.WinError()

    p_locked = kernel32.GlobalLock(h_global)
    if not p_locked:
        raise ctypes.WinError()
    ctypes.memmove(p_locked, blob, len(blob))
    kernel32.GlobalUnlock(h_global)

    # 打开剪贴板（可能被其他程序短暂占用，重试 5 次）
    opened = False
    for _ in range(5):
        if user32.OpenClipboard(0):
            opened = True
            break
        time.sleep(0.1)
    if not opened:
        raise ctypes.WinError()

    try:
        # 清空剪贴板原有内容
        user32.EmptyClipboard()
        # 写入 CF_HDROP；成功后内存所有权转移给系统，不能再 GlobalFree
        h_clip = user32.SetClipboardData(CF_HDROP, h_global)
        if not h_clip:
            # 写入失败：自行释放内存，避免泄漏
            kernel32.GlobalFree(h_global)
            raise ctypes.WinError()
    finally:
        # 无论成功失败都要关闭剪贴板
        user32.CloseClipboard()


def focus_chat_input(window):
    """
    把键盘焦点尽量放到微信群聊的输入框。

    优先用 UIAutomation 在微信窗口内找 Edit/Document 输入控件并 SetFocus；
    若微信 Qt 自绘控件不暴露给 UIA，则回退到按窗口比例点击输入框区域。

    参数：
        window: find_wechat_window()/activate_wechat() 返回的微信窗口控件。

    返回：
        True 表示已尝试聚焦（不保证微信内部真的获得焦点）；False 表示失败。
    """
    if window is None:
        log("focus_chat_input: 微信窗口为空，跳过聚焦")
        return False

    # 先尝试 UIA 控件级聚焦（比坐标更稳，不受窗口大小影响）
    try:
        for control_type in ("EditControl", "DocumentControl"):
            try:
                control = getattr(window, control_type)()
                # Exists(等待秒数, 轮询间隔)：确认控件真实存在
                if control is not None and control.Exists(0.5, 0.1):
                    control.SetFocus()
                    time.sleep(0.3)
                    log(f"已通过 UIA 聚焦聊天输入框: {control_type}")
                    return True
            except Exception as e:
                log(f"UIA 查找 {control_type} 失败: {e}")
    except Exception as e:
        log(f"UIA 聚焦输入框不可用，改用比例点击: {e}")

    # 回退：输入框是窗口中下部的大块区域，比底部小图标更宽容。
    # 以下比例为粗略校准值，若点偏可在日志里看实际坐标后微调。
    try:
        click_relative(window, 0.45, 0.80, "聊天输入框")
        return True
    except Exception as e:
        log(f"比例点击聊天输入框失败: {e}")
        return False


def choose_image_by_clipboard(image_path):
    """
    新的选图方案：不点击底部“图片/文件”按钮，也不弹系统文件选择框。

    流程：
    1. 激活并前置微信窗口；
    2. 聚焦群聊输入框（UIA 优先，比例点击兜底）；
    3. 把图片文件以 CF_HDROP 复制到剪贴板；
    4. 在输入框按 Ctrl+V 粘贴，等待微信生成图片预览；
    5. 截图留证。

    参数：
        image_path: 待发送图片的绝对路径。
    """
    import pyautogui

    if not os.path.isfile(image_path):
        raise FileNotFoundError(f"图片不存在: {image_path}")

    # 激活微信并前置窗口
    window = activate_wechat()
    validate_wechat_window(window, "粘贴图片")
    debug_step("准备粘贴图片", "先激活微信并聚焦聊天输入框", os.path.basename(image_path))

    # 聚焦输入框，确保 Ctrl+V 落到聊天框而不是别处
    focus_chat_input(window)
    time.sleep(0.4)

    # 把图片文件放进剪贴板（等价于资源管理器复制文件）
    set_clipboard_file(image_path)
    time.sleep(0.2)
    debug_step("图片已进入剪贴板", "准备在微信输入框执行 Ctrl+V", image_path)

    # 粘贴到微信输入框
    pyautogui.hotkey("ctrl", "v")

    # 等待微信解析文件并显示图片预览（大图可能稍慢）
    time.sleep(3.0)
    save_screenshot("after_clipboard_paste", debug=True)
    log(f"已通过剪贴板粘贴图片到输入框: {image_path}")
    debug_step("图片粘贴完成", "请确认图片预览出现在正确群聊输入框中", os.path.basename(image_path))


def choose_image(image_path):
    """
    在微信弹出的文件选择框中选择指定图片。

    步骤：
    1. 检查图片文件是否存在；
    2. 激活微信并点击图片按钮；
    3. 等待系统文件选择框；
    4. 点击文件名输入框；
    5. 复制图片完整路径并粘贴；
    6. 按 Enter 触发打开；
    7. 截图确认图片进入微信输入框。

    参数：
        image_path: 待发送图片的绝对路径。
    """
    import pyautogui
    import pyperclip

    # 先确认图片文件真实存在，避免打开一个无效路径
    if not os.path.isfile(image_path):
        raise FileNotFoundError(f"图片不存在: {image_path}")

    # 优先方案：剪贴板粘贴。
    # 优点：不依赖底部“图片/文件”小按钮的坐标，也不会被系统文件选择框卡住。
    try:
        choose_image_by_clipboard(image_path)
        return
    except Exception as e:
        # 新方案失败时记录原因并回退到原来的“点图片按钮 + 文件选择框”流程
        log(f"剪贴板粘贴方案失败，回退到文件选择框方案: {e}")
        save_screenshot("clipboard_failed")

    # 回退方案：激活微信并点击图片按钮
    window = activate_wechat()
    click_image_button(window)

    # 等待系统文件选择对话框出现
    dialog = wait_file_dialog()

    # 文件对话框出现后，点击文件名输入框，确保焦点不在微信聊天框。
    rect = get_window_rect(dialog)

    # 以下比例是根据当前 Windows 文件选择框布局校准的粗略位置
    name_x = int(rect.left + rect.width * 0.31)
    name_y = int(rect.top + rect.height * 0.735)
    pyautogui.click(name_x, name_y)
    time.sleep(0.4)

    # 把图片完整路径复制到剪贴板
    pyperclip.copy(image_path)

    # 全选文件名输入框原有内容，防止路径追加到旧内容后面
    pyautogui.hotkey("ctrl", "a")
    time.sleep(0.15)

    # 粘贴新的图片路径
    pyautogui.hotkey("ctrl", "v")
    time.sleep(0.6)
    save_screenshot("file_path_pasted")

    # 文件名框聚焦时按 Enter 会触发 Open；比点击坐标更稳。
    pyautogui.press("enter")

    # 等待微信加载图片预览
    time.sleep(3.0)
    save_screenshot("after_select_image")
    log(f"已在文件选择框选择图片: {image_path}")


def send_image():
    """
    图片进入输入框后，真实发送。

    关键：发送前必须重新把微信提到最前并聚焦输入框。之前“脚本点了发送却没发出去”，
    就是因为微信窗口被 cmd/PyCharm 遮挡，坐标点击落到了别的窗口。

    发送方式：
    1. 重新激活微信 + 聚焦输入框；
    2. 校验前台窗口确实是微信，否则中止，避免回车误发到 cmd/PyCharm；
    3. 优先按 Enter 发送（微信 PC 版默认 Enter 发送，不依赖右下角按钮坐标）。

    注意：只有 main() 检测到 --send 参数时才会调用本函数；默认 dry-run 不执行。
    """
    import pyautogui

    # 1) 重新激活微信并聚焦输入框（activate_wechat 内部会强制前置并处理登录页）
    window = activate_wechat()
    validate_wechat_window(window, "真实发送")
    time.sleep(0.4)
    focus_chat_input(window)
    time.sleep(0.4)

    user32 = ctypes.windll.user32
    wechat_hwnd = getattr(window, "NativeWindowHandle", None)

    # 2) 校验当前前台窗口是不是微信；不是就再强制前置一次并复查
    fg_hwnd = user32.GetForegroundWindow()
    if wechat_hwnd and fg_hwnd != wechat_hwnd:
        log(f"发送前前台不是微信(fg={fg_hwnd}, wechat={wechat_hwnd})，再次强制前置")
        force_foreground(wechat_hwnd)
        time.sleep(0.8)
        fg_hwnd = user32.GetForegroundWindow()

    # 记录发送前前台窗口标题，便于日志确认按键是否落到微信
    try:
        buf = ctypes.create_unicode_buffer(256)
        user32.GetWindowTextW(fg_hwnd, buf, 256)
        log(f"发送前前台窗口: hwnd={fg_hwnd}, title={buf.value!r}")
    except Exception:
        pass

    # 若仍不是微信，绝不按回车，避免误发到 cmd 或其他窗口
    if wechat_hwnd and fg_hwnd != wechat_hwnd:
        save_screenshot("send_abort_not_foreground")
        raise RuntimeError("发送前微信未在前台，已中止按回车；请手动把微信窗口置前再重试。")

    # 3) 回车发送（默认设置下 Enter 即发送）
    debug_step("准备按 Enter 发送", "发送前最后确认当前窗口是微信，且群聊和图片正确", f"fg_hwnd={fg_hwnd}")
    pyautogui.press("enter")
    time.sleep(2.0)
    save_screenshot("after_send_enter", debug=True)
    log("已按 Enter 尝试发送，请查看截图和微信群确认。")
    debug_step("已按 Enter", "请查看微信群和截图确认消息是否发出", "after_send_enter.png")


def main():
    """
    脚本主入口，负责解析参数并串联整个发送流程。

    命令行参数：
    - --group：目标群聊准确名称，必填；
    - --image：待发送图片绝对路径，必填；
    - --send：真实发送；不传时只做 dry-run；
    - --no-search：跳过搜索群，用于已手动打开目标群的调试。

    返回：
        0 表示流程正常结束；1 表示发生异常。
    """
    # 创建命令行参数解析器
    parser = argparse.ArgumentParser(description="微信电脑版图片发送模块")

    # 目标群聊名称；默认就是测试群，命令行不传也能跑
    parser.add_argument(
        "--group",
        default="每日读经测试群",
        help="目标群聊准确名称；默认：每日读经测试群",
    )

    # 图片路径，必须提供
    parser.add_argument("--image", required=True, help="待发送图片绝对路径")

    # 真实发送开关；action="store_true" 表示传入时为 True
    parser.add_argument(
        "--send",
        action="store_true",
        help="真实发送；默认 dry-run，只放入输入框",
    )

    # 跳过搜索群开关，适合手动打开群聊后的调试
    parser.add_argument(
        "--no-search",
        action="store_true",
        help="跳过搜索群，用于已手动打开目标群的调试",
    )

    # 调试模式：显示顶部步骤浮层、慢速移动鼠标、画目标点并保存调试截图
    parser.add_argument(
        "--debug-mouse",
        action="store_true",
        help="启用鼠标可视化调试：步骤浮层、慢速移动、目标点标记和调试截图",
    )

    # 逐步暂停：每个关键动作前等待回车，适合第一次核对坐标
    parser.add_argument(
        "--step-through",
        action="store_true",
        help="配合 --debug-mouse 使用，每一步等待回车继续",
    )

    # 解析命令行参数
    args = parser.parse_args()

    # 检查第三方依赖是否齐全
    import_dependencies()

    # 初始化调试状态和浮层；浮层创建失败不应阻断原流程
    if args.debug_mouse:
        DEBUG_STATE["enabled"] = True
        DEBUG_STATE["step_through"] = args.step_through
        try:
            DEBUG_STATE["overlay"] = DebugOverlay()
            DEBUG_STATE["overlay"].update(
                "微信自动化调试已开启",
                "鼠标会慢速移动，关键步骤会截图并显示目标位置",
                f"group={args.group}",
            )
        except Exception as e:
            log(f"调试浮层初始化失败，继续使用日志和截图调试: {e}")
            DEBUG_STATE["overlay"] = None

    # 记录本次运行参数，注意不要在日志中泄露无关隐私
    log(f"开始微信发送流程: group={args.group}, image={args.image}, send={args.send}, debug_mouse={args.debug_mouse}, step_through={args.step_through}")
    save_screenshot("start", debug=args.debug_mouse)

    try:
        # 第一步：打开目标群聊。
        # 如果指定 --no-search，则不搜索，只激活当前微信窗口。
        if not args.no_search:
            search_group(args.group)
        else:
            activate_wechat()

        # 第二步：选择图片，让图片进入微信输入框预览。
        choose_image(args.image)

        # 第三步：根据模式决定是否真实发送。
        if args.send:
            # 给人工一个短暂取消窗口，避免误操作
            log("3 秒后真实发送；如要取消请立即关闭脚本或按 Ctrl+C。")
            time.sleep(3)
            send_image()
            log("发送流程完成，请查看截图和微信会话确认。")
        else:
            # 默认 dry-run：图片已放入输入框，但不点击发送
            log("dry-run 完成：图片已放入输入框，未点击发送。请人工确认群名和图片。")
            save_screenshot("dry_run_ready")

        # 正常结束返回 0
        if DEBUG_STATE["overlay"] is not None:
            DEBUG_STATE["overlay"].update("流程完成", "请查看微信群、日志和调试截图", "")
            time.sleep(1.2)
            DEBUG_STATE["overlay"].close()
        return 0
    except Exception:
        # 任何异常都记录完整堆栈，并保存错误现场截图
        log("微信发送失败:\n" + traceback.format_exc())
        save_screenshot("error", debug=args.debug_mouse)
        if DEBUG_STATE["overlay"] is not None:
            DEBUG_STATE["overlay"].update("流程失败", "请查看 logs/wechat_sender.log 和 error 截图", "")
            time.sleep(2.0)
            DEBUG_STATE["overlay"].close()
        return 1


# Python 脚本入口判断：
# 直接运行本文件时执行 main()；被其他模块 import 时不会自动执行。
if __name__ == "__main__":
    raise SystemExit(main())

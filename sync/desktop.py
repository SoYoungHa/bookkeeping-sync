import ctypes
import json
import os
import sqlite3
import subprocess
import sys
import threading
import time
import tkinter as tk
from contextlib import closing
from datetime import datetime
from ipaddress import ip_network
from pathlib import Path
from tkinter import messagebox, ttk

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "qrcode-8.2.zip"))
import qrcode
from PIL import Image, ImageDraw, ImageTk

import ledger
from server import PORT, PRIVATE, PhoneServer

CONFIG_DIR = Path(os.environ.get("LOCALAPPDATA", str(HERE))) / "BookkeepingMobile" / "server"
PREFS_FILE = CONFIG_DIR / "desktop_prefs.json"

# Visual palette (aligned 1:1 with the Android "账簿" app)
C_PAPER = "#f4f3ec"
C_CARD = "#fffefa"
C_SOFT = "#ecefe9"
C_BORDER = "#e2e3d9"
C_INK = "#182e29"
C_DIM = "#606e68"
C_JADE = "#12665b"
C_JADE_DARK = "#0d4f46"
C_JADE_SOFT = "#e3f0ea"
C_HERO_1 = "#0f5349"
C_HERO_2 = "#1a7263"
C_HERO_INK = "#fffcf2"
C_HERO_DIM = "#c7e0d4"
C_DANGER = "#b84934"
C_DANGER_DARK = "#963928"
C_DANGER_SOFT = "#faeae6"
C_WARN_BG = "#faf0e1"
C_WARN_BORDER = "#e8cfa9"
C_WARN_INK = "#984a1f"


def enable_hidpi():
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def tint_titlebar(root, bg_hex=C_HERO_1, fg_hex=C_HERO_INK):
    """Apply Windows 11 DWM caption color so the title bar blends into the hero header."""
    try:
        root.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(root.winfo_id())
        if not hwnd:
            hwnd = root.winfo_id()

        def to_colorref(h):
            h = h.lstrip("#")
            r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
            return ctypes.c_int(r | (g << 8) | (b << 16))

        dwm = ctypes.windll.dwmapi.DwmSetWindowAttribute
        c_bg = to_colorref(bg_hex)
        c_fg = to_colorref(fg_hex)
        dwm(hwnd, 35, ctypes.byref(c_bg), ctypes.sizeof(c_bg))  # DWMWA_CAPTION_COLOR
        dwm(hwnd, 36, ctypes.byref(c_fg), ctypes.sizeof(c_fg))  # DWMWA_TEXT_COLOR
    except Exception:
        pass


def make_app_icon():
    size = 64
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((2, 2, size - 3, size - 3), radius=15, fill="#11594f")
    d.rounded_rectangle((17, 13, 47, 51), radius=5, fill="#fff8e5")
    d.rectangle((21, 13, 24, 51), fill="#11594f")
    d.rectangle((28, 22, 42, 25), fill="#11594f")
    d.rectangle((28, 30, 39, 33), fill="#11594f")
    d.ellipse((35, 34, 53, 52), fill="#c7783c")
    d.rectangle((40, 42, 48, 44), fill="#fff8e5")
    d.rectangle((43, 39, 45, 47), fill="#fff8e5")
    return ImageTk.PhotoImage(img)


def make_hero_bg(width, height):
    """Smooth diagonal jade gradient with subtle geometric rings (matches Android Hero card)."""
    w, h = max(width, 400), max(height, 84)
    img = Image.new("RGB", (w, h), C_HERO_1)
    r1, g1, b1 = 15, 83, 73
    r2, g2, b2 = 26, 114, 99
    draw = ImageDraw.Draw(img, "RGBA")
    for x in range(w):
        t = x / max(1, w - 1)
        r = int(r1 + (r2 - r1) * t)
        g = int(g1 + (g2 - g1) * t)
        b = int(b1 + (b2 - b1) * t)
        draw.line([(x, 0), (x, h)], fill=(r, g, b))
    draw.ellipse((w - 170, -76, w + 46, 140), outline=(255, 255, 255, 34), width=2)
    draw.ellipse((w - 134, -52, w + 26, 108), outline=(255, 255, 255, 26), width=2)
    return ImageTk.PhotoImage(img)


def draw_rounded_rect(canvas, x1, y1, x2, y2, r, **kwargs):
    pts = [
        x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r,
        x2, y2 - r, x2, y2, x2 - r, y2, x1 + r, y2,
        x1, y2, x1, y2 - r, x1, y1 + r, x1, y1,
    ]
    return canvas.create_polygon(pts, smooth=True, splinesteps=24, **kwargs)


class PillButton(tk.Canvas):
    """Crisp custom rounded button with hover and disabled states."""

    def __init__(self, parent, text, command, bg=C_JADE, fg="#ffffff",
                 hover=C_JADE_DARK, outline="", height=40, radius=12,
                 font=("Microsoft YaHei UI", 10, "bold"), parent_bg=C_CARD):
        super().__init__(parent, height=height, bg=parent_bg, highlightthickness=0, bd=0, cursor="hand2")
        self._text = text
        self._cmd = command
        self._bg = bg
        self._fg = fg
        self._hover = hover
        self._outline = outline
        self._radius = radius
        self._font = font
        self._disabled = False
        self._over = False
        self.bind("<Configure>", lambda _e: self._draw())
        self.bind("<Enter>", lambda _e: self._set_over(True))
        self.bind("<Leave>", lambda _e: self._set_over(False))
        self.bind("<ButtonRelease-1>", self._click)

    def _set_over(self, val):
        if self._disabled:
            return
        self._over = val
        self._draw()

    def _click(self, e):
        if self._disabled:
            return
        if 0 <= e.x <= self.winfo_width() and 0 <= e.y <= self.winfo_height():
            self._cmd()

    def configure_btn(self, *, text=None, bg=None, fg=None, hover=None, outline=None, disabled=None):
        if text is not None:
            self._text = text
        if bg is not None:
            self._bg = bg
        if fg is not None:
            self._fg = fg
        if hover is not None:
            self._hover = hover
        if outline is not None:
            self._outline = outline
        if disabled is not None:
            self._disabled = disabled
            self.config(cursor="" if disabled else "hand2")
        self._draw()

    def _draw(self):
        self.delete("all")
        w = max(self.winfo_width(), 40)
        h = max(self.winfo_height(), 28)
        fill = "#cbd3ce" if self._disabled else (self._hover if self._over else self._bg)
        fg = "#ffffff" if (self._disabled and not self._outline) else ("#9aa6a0" if self._disabled else self._fg)
        outline = "" if self._disabled and not self._outline else self._outline
        draw_rounded_rect(self, 1, 1, w - 2, h - 2, self._radius, fill=fill, outline=outline, width=1 if outline else 0)
        self.create_text(w / 2, h / 2, text=self._text, fill=fg, font=self._font)


class ToggleSwitch(tk.Canvas):
    """Smooth modern pill toggle switch."""

    def __init__(self, parent, initial=False, on_change=None, parent_bg=C_CARD, scale=1.0):
        self._s = max(1.0, scale)
        w, h = int(round(48 * self._s)), int(round(26 * self._s))
        super().__init__(parent, width=w, height=h, bg=parent_bg, highlightthickness=0, bd=0, cursor="hand2")
        self._sw, self._sh = w, h
        self._value = bool(initial)
        self._on_change = on_change
        self.bind("<ButtonRelease-1>", self._toggle)
        self._draw()

    def get(self):
        return self._value

    def _toggle(self, _e=None):
        self._value = not self._value
        self._draw()
        if self._on_change:
            self._on_change(self._value)

    def _draw(self):
        self.delete("all")
        s = self._s
        bg = C_JADE if self._value else "#d0d6d1"
        draw_rounded_rect(self, 1, 1, self._sw - 1, self._sh - 1, int(round(12 * s)), fill=bg, outline="")
        pad = int(round(4 * s))
        dia = self._sh - pad * 2
        kx = self._sw - pad - dia if self._value else pad
        self.create_oval(kx, pad, kx + dia, pad + dia, fill="#ffffff", outline="")


def load_prefs():
    try:
        if PREFS_FILE.exists():
            return json.loads(PREFS_FILE.read_text("utf8"))
    except Exception:
        pass
    return {"allow_writes": False}


def save_prefs(prefs):
    try:
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        tmp = PREFS_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(prefs, ensure_ascii=False, indent=2), encoding="utf8")
        os.replace(tmp, PREFS_FILE)
    except Exception:
        pass


def networks():
    cmd = r"""
    $ErrorActionPreference='Stop'
    [Console]::OutputEncoding = [System.Text.Encoding]::UTF8
    $profiles=Get-NetConnectionProfile | Where-Object { $_.NetworkCategory -eq 'Private' }
    $results=@(foreach ($p in $profiles) {
        Get-NetIPAddress -InterfaceIndex $p.InterfaceIndex -AddressFamily IPv4 -AddressState Preferred |
        Select-Object IPAddress,PrefixLength,InterfaceAlias,@{Name='profile';Expression={$p.Name}}
    })
    ConvertTo-Json -InputObject $results -Compress
    """
    raw = subprocess.check_output(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", cmd],
        creationflags=subprocess.CREATE_NO_WINDOW,
        timeout=18,
        stderr=subprocess.DEVNULL,
    )
    options = []
    for item in json.loads(raw.decode("utf-8-sig")):
        ip = item["IPAddress"]
        prefix = int(item["PrefixLength"])
        if any(ip_network(f"{ip}/{prefix}", strict=False).subnet_of(net) for net in PRIVATE):
            options.append((ip, prefix, item["InterfaceAlias"], item["profile"]))
    return options


def backup():
    dest = ledger.ROOT / "data/backups"
    dest.mkdir(parents=True, exist_ok=True)
    path = dest / ("before_android_" + datetime.now().strftime("%Y%m%d") + ".db")
    if path.exists():
        return
    tmp = path.with_suffix(".tmp")
    with closing(sqlite3.connect(ledger.BOOK.as_uri() + "?mode=ro", uri=True)) as src, closing(sqlite3.connect(tmp)) as out:
        src.backup(out)
        if out.execute("pragma quick_check").fetchone()[0] != "ok":
            raise RuntimeError("备份校验失败")
    tmp.replace(path)


def make_styled_qr(payload, scale=1.0):
    qr = qrcode.QRCode(box_size=6, border=2, error_correction=qrcode.constants.ERROR_CORRECT_M)
    qr.add_data(payload)
    qr.make(fit=True)
    raw = qr.make_image(fill_color="#104f46", back_color="#fffefa").get_image().convert("RGBA")
    side = int(round(184 * max(1.0, scale)))
    raw = raw.resize((side, side), Image.Resampling.NEAREST)
    pad = int(round(14 * max(1.0, scale)))
    card = Image.new("RGBA", (side + pad * 2, side + pad * 2), (0, 0, 0, 0))
    d = ImageDraw.Draw(card)
    d.rounded_rectangle((1, 1, card.width - 2, card.height - 2), radius=int(round(16 * max(1.0, scale))), fill="#fffefa", outline="#d4ded8", width=2)
    card.paste(raw, (pad, pad))
    return ImageTk.PhotoImage(card)


class Panel:
    def __init__(self, root):
        self.root = root
        self.server = None
        self.viewed = None
        self.card = None
        self.choices = []
        self.scanning = False
        self.prefs = load_prefs()
        self.allow_writes = bool(self.prefs.get("allow_writes", False))
        self._qr_image = None
        self._hero_bg = None
        self._icon = make_app_icon()

        root.title("账簿 · 安卓同步")
        root.iconphoto(True, self._icon)
        root.configure(bg=C_PAPER)
        root.resizable(False, False)

        # Compute HiDPI scale factor so geometry and canvas items match font scaling
        self.s = max(1.0, root.winfo_fpixels("1i") / 96.0)
        px = lambda n: max(1, int(round(n * self.s)))
        self.px = px

        win_w, win_h = px(540), px(740)
        self._win_w = win_w
        self._hero_h = px(94)
        sw = root.winfo_screenwidth()
        sh = root.winfo_screenheight()
        x = max(20, (sw - win_w) // 2)
        y = max(20, (sh - win_h) // 2 - px(20))
        root.geometry(f"{win_w}x{win_h}+{x}+{y}")

        style = ttk.Style(root)
        try:
            style.theme_use("vista")
        except Exception:
            pass
        style.configure("Ledger.TCombobox", padding=(px(8), px(6)), font=("Microsoft YaHei UI", 9))

        # ── Hero Header Banner ────────────────────────────────────
        self.hero = tk.Canvas(root, width=win_w, height=self._hero_h, bg=C_HERO_1, highlightthickness=0, bd=0)
        self.hero.pack(fill="x")
        self._draw_hero(win_w, self._hero_h, running=False)

        # ── Main Body ─────────────────────────────────────────────
        body = tk.Frame(root, bg=C_PAPER, padx=px(20), pady=px(14))
        body.pack(fill="both", expand=True)

        # 3-Tile Ledger Metadata Strip
        strip = tk.Frame(body, bg=C_PAPER)
        strip.pack(fill="x", pady=(0, px(12)))
        strip.columnconfigure((0, 1, 2), weight=1, uniform="meta")
        self.meta_entries = self._metric_tile(strip, 0, "账目总数", "—")
        self.meta_accounts = self._metric_tile(strip, 1, "账户数量", "—")
        self.meta_span = self._metric_tile(strip, 2, "覆盖周期", "—")

        # ── Control Card (Network + Mode + Power) ─────────────────
        ctrl = self._card(body)
        ctrl.pack(fill="x", pady=(0, px(12)))

        top_row = tk.Frame(ctrl, bg=C_CARD)
        top_row.pack(fill="x")
        tk.Label(top_row, text="家庭专用网络", bg=C_CARD, fg=C_DIM,
                 font=("Microsoft YaHei UI", 9, "bold")).pack(side="left")
        self.net_badge = tk.Label(top_row, text="扫描中…", bg=C_CARD, fg=C_DIM,
                                  font=("Microsoft YaHei UI", 9))
        self.net_badge.pack(side="right")

        net_row = tk.Frame(ctrl, bg=C_CARD)
        net_row.pack(fill="x", pady=(px(6), px(10)))
        self.network = ttk.Combobox(net_row, state="readonly", style="Ledger.TCombobox",
                                    font=("Microsoft YaHei UI", 9))
        self.network.pack(side="left", fill="x", expand=True, padx=(0, px(8)))
        self.refresh_btn = PillButton(
            net_row, "刷新", self.scan,
            bg=C_SOFT, fg=C_INK, hover="#dfe5de", height=px(32), radius=px(9),
            font=("Microsoft YaHei UI", 9), parent_bg=C_CARD
        )
        self.refresh_btn.config(width=px(64))
        self.refresh_btn.pack(side="right")

        # Divider
        tk.Frame(ctrl, bg=C_BORDER, height=1).pack(fill="x", pady=(px(2), px(10)))

        # Mode switch row
        mode_row = tk.Frame(ctrl, bg=C_CARD)
        mode_row.pack(fill="x", pady=(0, px(12)))
        mode_txt = tk.Frame(mode_row, bg=C_CARD)
        mode_txt.pack(side="left", fill="x", expand=True)
        tk.Label(mode_txt, text="允许手机写入电脑账本", bg=C_CARD, fg=C_INK,
                 font=("Microsoft YaHei UI", 9, "bold")).pack(anchor="w")
        self.mode_desc = tk.Label(mode_txt, text="", bg=C_CARD, fg=C_DIM,
                                  font=("Microsoft YaHei UI", 9))
        self.mode_desc.pack(anchor="w", pady=(px(1), 0))
        self.mode_switch = ToggleSwitch(mode_row, initial=self.allow_writes, on_change=self.on_mode_change, parent_bg=C_CARD, scale=self.s)
        self.mode_switch.pack(side="right", padx=(px(10), 0))
        self._update_mode_desc()

        # Primary Start/Stop button
        self.power = PillButton(ctrl, "开启同步", self.toggle, height=px(42), radius=px(12), parent_bg=C_CARD)
        self.power.pack(fill="x")

        # ── Pairing & Status Stage Card ───────────────────────────
        stage = self._card(body)
        stage.pack(fill="both", expand=True, pady=(0, px(12)))

        stage_head = tk.Frame(stage, bg=C_CARD)
        stage_head.pack(fill="x")
        self.status_lbl = tk.Label(stage_head, text="准备就绪", bg=C_CARD, fg=C_INK,
                                   font=("Microsoft YaHei UI", 10, "bold"))
        self.status_lbl.pack(side="left")
        self.dev_badge = tk.Label(stage_head, text="0 台已授权", bg=C_SOFT, fg=C_DIM,
                                  font=("Microsoft YaHei UI", 9, "bold"), padx=px(8), pady=px(2))
        self.dev_badge.pack(side="right")

        self.help_lbl = tk.Label(
            stage,
            text="开启同步后，手机打开「账簿」App 即可自动拉取最新账单；首次使用请扫描下方二维码配对。",
            bg=C_CARD, fg=C_DIM, font=("Microsoft YaHei UI", 9),
            wraplength=px(464), justify="left", anchor="w",
        )
        self.help_lbl.pack(fill="x", pady=(px(6), px(8)))

        # Center showcase area (QR or 6-digit PIN or Standby)
        self.center = tk.Frame(stage, bg=C_CARD)
        self.center.pack(fill="both", expand=True)

        self.qr_lbl = tk.Label(self.center, bg=C_CARD)
        self.pin_box = tk.Frame(self.center, bg=C_WARN_BG, highlightbackground=C_WARN_BORDER,
                                highlightthickness=1, padx=px(18), pady=px(14))
        tk.Label(self.pin_box, text="请确认手机屏幕显示了相同的六位核对码",
                 bg=C_WARN_BG, fg=C_WARN_INK, font=("Microsoft YaHei UI", 9)).pack()
        self.pin_lbl = tk.Label(self.pin_box, text="", bg=C_WARN_BG, fg=C_WARN_INK,
                                font=("Consolas", 24, "bold"))
        self.pin_lbl.pack(pady=(px(6), px(2)))

        self.countdown_lbl = tk.Label(self.center, text="", bg=C_CARD, fg=C_DIM,
                                      font=("Microsoft YaHei UI", 9))
        self.standby_lbl = tk.Label(
            self.center,
            text="电脑看板仍仅限本机访问\n所有同步流量均通过局域网 TLS 加密传输",
            bg=C_SOFT, fg=C_DIM, font=("Microsoft YaHei UI", 9),
            padx=px(20), pady=px(22), justify="center",
        )
        self.standby_lbl.pack(expand=True, fill="x", pady=px(12))

        # Stage bottom action bar
        self.act_bar = tk.Frame(stage, bg=C_CARD)
        self.act_bar.pack(fill="x", pady=(px(8), 0))
        self.btn_yes = PillButton(self.act_bar, "一致，允许此手机同步", lambda: self.decide(True),
                                  height=px(36), radius=px(10), font=("Microsoft YaHei UI", 9, "bold"), parent_bg=C_CARD)
        self.btn_no = PillButton(self.act_bar, "拒绝", lambda: self.decide(False),
                                 bg=C_CARD, fg=C_DANGER, hover=C_DANGER_SOFT, outline="#e3c0b8",
                                 height=px(36), radius=px(10), font=("Microsoft YaHei UI", 9), parent_bg=C_CARD)
        self.btn_new = PillButton(self.act_bar, "生成新配对码", self.make_code,
                                  bg=C_JADE_SOFT, fg=C_JADE, hover="#d4e7de",
                                  height=px(36), radius=px(10), font=("Microsoft YaHei UI", 9, "bold"), parent_bg=C_CARD)
        self.btn_revoke = PillButton(self.act_bar, "撤销全部授权", self.forget,
                                     bg=C_CARD, fg=C_DANGER, hover=C_DANGER_SOFT, outline="#e3c0b8",
                                     height=px(36), radius=px(10), font=("Microsoft YaHei UI", 9), parent_bg=C_CARD)

        # ── Activity Timeline Card ────────────────────────────────
        log_card = self._card(body, padx=px(14), pady=px(10))
        log_card.pack(fill="x")
        tk.Label(log_card, text="同步动态", bg=C_CARD, fg=C_DIM,
                 font=("Microsoft YaHei UI", 9, "bold")).pack(anchor="w")
        self.logs_lbl = tk.Label(log_card, text="等待开启同步服务…", bg=C_CARD, fg=C_INK,
                                 font=("Consolas", 9), anchor="nw", justify="left", height=3)
        self.logs_lbl.pack(fill="x", pady=(px(4), 0))

        tint_titlebar(root)
        root.protocol("WM_DELETE_WINDOW", self.close)
        self.refresh_meta()
        self.scan()
        self.tick()
        self.watch()

    def _card(self, parent, padx=None, pady=None):
        return tk.Frame(parent, bg=C_CARD, highlightbackground=C_BORDER, highlightthickness=1,
                        padx=self.px(16) if padx is None else padx,
                        pady=self.px(12) if pady is None else pady)

    def _metric_tile(self, parent, col, label, value):
        px = self.px
        tile = tk.Frame(parent, bg=C_CARD, highlightbackground=C_BORDER, highlightthickness=1, padx=px(12), pady=px(9))
        pad_l = 0 if col == 0 else px(5)
        pad_r = 0 if col == 2 else px(5)
        tile.grid(row=0, column=col, sticky="nsew", padx=(pad_l, pad_r))
        tk.Label(tile, text=label, bg=C_CARD, fg=C_DIM, font=("Microsoft YaHei UI", 8)).pack(anchor="w")
        val_lbl = tk.Label(tile, text=value, bg=C_CARD, fg=C_INK, font=("Microsoft YaHei UI", 10, "bold"))
        val_lbl.pack(anchor="w", pady=(px(2), 0))
        return val_lbl

    def _draw_hero(self, w, h, running=False, subtitle="家庭局域网加密同步 · 关闭窗口即自动停止"):
        px = self.px
        self.hero.delete("all")
        self._hero_bg = make_hero_bg(w, h)
        self.hero.create_image(0, 0, anchor="nw", image=self._hero_bg)
        # Emblem seal
        draw_rounded_rect(self.hero, px(22), px(24), px(64), px(66), px(11), fill="#fff8e5", outline="")
        self.hero.create_text(px(43), px(45), text="账", fill=C_HERO_1, font=("Microsoft YaHei UI", 16, "bold"))
        # Title & subtitle
        self.hero.create_text(px(78), px(34), anchor="w", text="账簿 · 电脑同步中心", fill=C_HERO_INK,
                              font=("Microsoft YaHei UI", 13, "bold"))
        self.hero.create_text(px(78), px(59), anchor="w", text=subtitle, fill=C_HERO_DIM,
                              font=("Microsoft YaHei UI", 9))
        # Status pill top-right
        pill_bg = "#258c7a" if running else "#114a41"
        pill_out = "#4ea899" if running else "#2c6d62"
        pill_fg = "#ffffff" if running else C_HERO_DIM
        pill_txt = "● 同步中" if running else "○ 未开启"
        draw_rounded_rect(self.hero, w - px(106), px(30), w - px(22), px(58), px(13), fill=pill_bg, outline=pill_out, width=1)
        self.hero.create_text(w - px(64), px(44), text=pill_txt, fill=pill_fg, font=("Microsoft YaHei UI", 9, "bold"))

    def _update_mode_desc(self):
        if self.allow_writes:
            self.mode_desc.config(text="当前：双向同步（允许手机端新增或修改账目）", fg=C_WARN_INK)
        else:
            self.mode_desc.config(text="当前：只读同步（推荐，仅电脑单向推送到手机）", fg=C_JADE)

    def refresh_meta(self):
        try:
            ledger.configure()
            meta = ledger.summary_meta()
            self.meta_entries.config(text=f"{meta['entries']:,} 笔")
            self.meta_accounts.config(text=f"{meta['accounts']} 个")
            if meta["min_date"] and meta["max_date"]:
                self.meta_span.config(text=f"{meta['min_date'][:7]} ~ {meta['max_date'][:7]}")
            else:
                self.meta_span.config(text="暂无账目")
        except Exception:
            self.meta_entries.config(text="读取失败")

    def on_mode_change(self, allow):
        self.allow_writes = bool(allow)
        self.prefs["allow_writes"] = self.allow_writes
        save_prefs(self.prefs)
        self._update_mode_desc()
        if self.server:
            self.server.read_only = not self.allow_writes
            mode_text = "双向同步（允许手机写入）" if self.allow_writes else "只读同步（仅电脑→手机）"
            self.server.pairing.logs.append(time.strftime("%H:%M:%S") + f"  切换为{mode_text}")

    def scan(self):
        if self.scanning:
            return
        self.scanning = True
        self.net_badge.config(text="正在刷新…", fg=C_DIM)

        def worker():
            try:
                choices = networks()
            except Exception:
                choices = []
            self.root.after(0, lambda: self.set_network(choices))

        threading.Thread(target=worker, daemon=True).start()

    def watch(self):
        if self.server:
            self.scan()
        self.root.after(15000, self.watch)

    def set_network(self, choices):
        self.scanning = False
        if self.server:
            if self.card in choices:
                return
            self.stop()
            messagebox.showwarning("同步已停止", "专用网络已更换或断开，请重新选择。")
        self.choices = choices
        self.network["values"] = [f"{alias}  ·  {ip}  ({profile})" for ip, _, alias, profile in choices]
        if choices:
            self.network.current(0)
            self.net_badge.config(text=f"发现 {len(choices)} 个专用网络", fg=C_JADE)
            self.status_lbl.config(text="准备就绪 · 点击上方开启同步", fg=C_INK)
            self.power.configure_btn(disabled=False)
        else:
            self.network.set("")
            self.net_badge.config(text="未发现专用网络", fg=C_DANGER)
            self.status_lbl.config(text="未检测到家庭专用网络", fg=C_DANGER)
            self.help_lbl.config(text="请确认电脑已连接家庭网络，且 Windows 网络类型已设为「专用网络」。")
            self.power.configure_btn(disabled=True)

    def _clear_stage_center(self):
        for w in (self.qr_lbl, self.pin_box, self.countdown_lbl, self.standby_lbl):
            w.pack_forget()

    def _clear_act_bar(self):
        for b in (self.btn_yes, self.btn_no, self.btn_new, self.btn_revoke):
            b.pack_forget()

    def toggle(self):
        if self.server:
            return self.stop()
        idx = self.network.current()
        if idx < 0:
            return
        try:
            self.card = self.choices[idx]
            ip, prefix, _, _ = self.card
            ledger.configure()
            self.refresh_meta()
            backup()
            self.server = PhoneServer(CONFIG_DIR, ip, prefix, read_only=not self.allow_writes)
            threading.Thread(target=self.server.serve_forever, daemon=True).start()
            self.network.config(state="disabled")
            self.refresh_btn.configure_btn(disabled=True)
            self.power.configure_btn(text="停止同步", bg=C_DANGER, hover=C_DANGER_DARK)
            self._draw_hero(self._win_w, self._hero_h, running=True, subtitle=f"正在监听 {ip}:{PORT} · 局域网 TLS 加密")
            self.server.pairing.logs.append(
                time.strftime("%H:%M:%S") + f"  服务已启动（{'双向' if self.allow_writes else '只读'}模式）"
            )
            if not any(d["expires"] > time.time() for d in self.server.pairing.devices.values()):
                self.make_code()
            else:
                self._clear_stage_center()
                self.standby_lbl.config(text="服务运行中 · 已授权手机打开 App 后将自动同步\n需要绑定新手机时，请点击下方「生成新配对码」")
                self.standby_lbl.pack(expand=True, fill="x", pady=14)
        except Exception as e:
            messagebox.showerror("无法启动同步", str(e))

    def make_code(self):
        if not self.server:
            return
        secret = self.server.pairing.issue()
        payload = f"BK1|{self.card[0]}|{PORT}|{self.server.pin}|{secret}"
        self._qr_image = make_styled_qr(payload, self.s)
        self.qr_lbl.config(image=self._qr_image)
        self._clear_stage_center()
        self.qr_lbl.pack(pady=(2, 4))
        self.countdown_lbl.pack()
        self.help_lbl.config(text="请用手机「账簿」App 扫描下方配对二维码，核对两端六位数字一致后批准。")

    def tick(self):
        if self.server:
            p = self.server.pairing
            secs = max(0, int(p.until - time.time()))
            self.viewed = p.request if secs else None
            cnt = sum(x["expires"] > time.time() for x in p.devices.values())
            mode_tag = "双向同步" if not self.server.read_only else "只读同步"
            self.status_lbl.config(text=f"{self.card[0]}:{PORT}  ·  {mode_tag}", fg=C_JADE)
            self.dev_badge.config(text=f"{cnt} 台已授权", bg=C_JADE_SOFT if cnt else C_SOFT,
                                  fg=C_JADE if cnt else C_DIM)

            if self.viewed:
                spaced = " ".join(self.viewed[1][:3]) + "   " + " ".join(self.viewed[1][3:])
                self.pin_lbl.config(text=spaced)
                self._clear_stage_center()
                self.pin_box.pack(expand=True, fill="x", pady=12)
                self.countdown_lbl.config(text=f"请在 {secs} 秒内确认是否允许此设备")
                self.countdown_lbl.pack()
                self.help_lbl.config(text="收到新手机配对请求，请核对手机上的六位数字完全一致后再批准。")
                self._clear_act_bar()
                yes_txt = "一致，允许读写同步" if not self.server.read_only else "一致，允许只读同步"
                self.btn_yes.configure_btn(text=yes_txt)
                self.btn_yes.pack(side="left", fill="x", expand=True, padx=(0, 8))
                self.btn_no.config(width=self.px(92))
                self.btn_no.pack(side="right")
            else:
                if secs:
                    self.countdown_lbl.config(text=f"配对码 {secs} 秒后自动失效")
                else:
                    if self.qr_lbl.winfo_ismapped() or self.pin_box.winfo_ismapped():
                        self._clear_stage_center()
                        self.standby_lbl.config(
                            text="已授权手机可随时自动同步\n添加新手机或重新配对，请点击下方「生成新配对码」"
                        )
                        self.standby_lbl.pack(expand=True, fill="x", pady=14)
                    self.help_lbl.config(text="同一家庭 Wi-Fi 下，手机打开「账簿」App 即可自动同步最新账目。")
                self._clear_act_bar()
                self.btn_new.pack(side="left", fill="x", expand=True, padx=(0, 8))
                self.btn_revoke.config(width=self.px(130))
                self.btn_revoke.pack(side="right")

            recent = list(p.logs)[-3:]
            self.logs_lbl.config(text="\n".join(recent) if recent else "等待手机连接…")
        self.root.after(400, self.tick)

    def decide(self, ok):
        if self.server:
            self.server.pairing.decide(self.viewed, ok)

    def forget(self):
        if self.server and messagebox.askyesno("撤销全部设备授权", "所有已配对手机都需要重新扫码配对。\n手机上已下载的离线账单副本不会被清除。"):
            self.server.pairing.revoke()

    def stop(self):
        if self.server:
            self.server.stop()
        self.server = None
        self.viewed = None
        self.network.config(state="readonly")
        self.refresh_btn.configure_btn(disabled=False)
        self.power.configure_btn(text="开启同步", bg=C_JADE, hover=C_JADE_DARK)
        self._draw_hero(self._win_w, self._hero_h, running=False)
        self.status_lbl.config(text="同步已停止", fg=C_INK)
        self.dev_badge.config(text="未运行", bg=C_SOFT, fg=C_DIM)
        self.help_lbl.config(text="开启同步后，手机打开「账簿」App 即可自动拉取最新账单；首次使用请扫描二维码配对。")
        self._clear_stage_center()
        self.standby_lbl.config(text="电脑看板仍仅限本机访问\n所有同步流量均通过局域网 TLS 加密传输")
        self.standby_lbl.pack(expand=True, fill="x", pady=14)
        self._clear_act_bar()
        self.logs_lbl.config(text="同步服务已停止")

    def close(self):
        self.stop()
        self.root.destroy()


if __name__ == "__main__":
    enable_hidpi()
    root = tk.Tk()
    Panel(root)
    root.mainloop()

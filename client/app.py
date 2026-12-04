"""Ứng dụng client Tkinter: đăng nhập -> màn hình phân hệ -> menu chức năng -> giao diện thao tác."""
import threading
import time
import tkinter as tk
from tkinter import messagebox, ttk

from client.modules import modules_for
from client.net import Connection
from client.ui_kit import (ACCENT, BG, DARK, FG, _BORDER, _CARD, _ERROR, _GOLD, _HEADING_BG, _LIGHT_ACC,
                           _SECONDARY, _SIDEBAR, _SUCCESS, _accent_button, _subtle_button, ask_dialog)

ROLE_TITLE = {"ADMIN": "Quản trị hệ thống", "QUANLY": "Quản lý", "CHUQUAN": "Chủ quán", "THUNGAN": "Thu ngân",
              "PHUCVU": "Nhân viên phục vụ", "PHACHE": "Nhân viên pha chế", "KHACH_BAN": "Khách tại quán",
              "KHACH_TK": "Khách đặt bàn từ xa"}

PUSH_TEXT = {
    "ORDER_READY": lambda p: f"Món của {p['table']} đã sẵn sàng (đơn #{p['order_id']})",
    "STAFF_CALLED": lambda p: f"{p['table']} gọi nhân viên",
    "SERVICE_REQUEST_NEW": lambda p: f"{p['table']} gửi yêu cầu chọn món (đơn #{p['order_id']})",
    "KITCHEN_NEW_ORDER": lambda p: f"Có đơn mới từ phục vụ: {p['table']} (đơn #{p['order_id']})",
    "ALERT_LATE_ORDER": lambda p: f"ĐƠN TRỄ: {p['table']}, chờ {p['wait_min']} phút ({p['items']})",
    "PAYMENT_REQUESTED": lambda p: f"{p['table']} yêu cầu thanh toán (đơn #{p['order_id']})",
    "PAYMENT_DONE": lambda p: f"Đã thanh toán đơn #{p['order_id']} ({p['table']})",
    "RESERVATION_NEW": lambda p: f"Đặt bàn mới/cập nhật từ {p['name']} (mã {p['id']})",
    "RESERVATION_UPDATED": lambda p: f"Đặt bàn #{p['id']} của bạn: {p['status']}",
    "MENU_UPDATED": lambda p: "Thực đơn vừa được cập nhật",
}
TOAST_TYPES = set(PUSH_TEXT) - {"MENU_UPDATED"}
KEEP_LOG = {"ORDER_READY", "STAFF_CALLED", "ALERT_LATE_ORDER"}


_F = "Segoe UI"
_F_BOLD = "Segoe UI Semibold"
_CARD_HOVER = "#FFF8F1"


def _entry(parent, var, show="", width=30):
    """Ô nhập có viền; viền chuyển sang màu cà phê khi đang gõ (độ dày cố định nên không bị giật)."""
    return tk.Entry(parent, textvariable=var, show=show, width=width, font=(_F, 12), bg=_CARD, fg=FG,
                    insertbackground=FG, relief="flat", bd=0, highlightthickness=2,
                    highlightbackground=_BORDER, highlightcolor=ACCENT)


def _field(parent, label, var, show="", on_enter=None):
    """Nhãn nhỏ phía trên + ô nhập, trả về ô nhập."""
    tk.Label(parent, text=label, bg=_CARD, fg=_SECONDARY, font=(_F, 9), anchor="w").pack(fill="x", pady=(10, 3))
    e = _entry(parent, var, show)
    e.pack(fill="x", ipady=5)
    if on_enter:
        e.bind("<Return>", lambda ev: on_enter())
    return e


def _ghost_button(parent, text, command):
    """Nút nhạt dùng trên thanh tiêu đề nền nâu đậm."""
    b = tk.Button(parent, text=text, command=command, bg="#4A2F1B", fg="#F5EDE4", activebackground="#5E3D25",
                  activeforeground="#FFFFFF", font=(_F, 10), relief="flat", bd=0, cursor="hand2", padx=14, pady=6)
    b.bind("<Enter>", lambda e: b.configure(bg="#5E3D25"))
    b.bind("<Leave>", lambda e: b.configure(bg="#4A2F1B"))
    return b


def _header_bar(parent):
    """Thanh tiêu đề nền nâu đậm dùng chung cho màn hình chính và màn hình phân hệ."""
    bar = tk.Frame(parent, bg=_SIDEBAR)
    bar.pack(fill="x")
    tk.Frame(parent, bg=_GOLD, height=2).pack(fill="x")
    return bar


class _Tabs(tk.Frame):
    """Thanh chọn loại đăng nhập dạng nút phân đoạn (thay cho ttk.Notebook mặc định)."""

    def __init__(self, parent, container):
        super().__init__(parent, bg=_HEADING_BG, padx=3, pady=3)
        self.container, self.btns, self.pages = container, {}, {}

    def add(self, key, label, page):
        b = tk.Label(self, text=label, font=(_F_BOLD, 10), bg=_HEADING_BG, fg=_SECONDARY, padx=10, pady=7,
                     cursor="hand2")
        b.pack(side="left", expand=True, fill="x")
        b.bind("<Button-1>", lambda e: self.select(key))
        self.btns[key], self.pages[key] = b, page

    def select(self, key):
        for k, b in self.btns.items():
            on = k == key
            b.configure(bg=ACCENT if on else _HEADING_BG, fg="#FFFFFF" if on else _SECONDARY)
            if on:
                self.pages[k].pack(in_=self.container, fill="x")
            else:
                self.pages[k].pack_forget()


class App:
    def __init__(self, root, config):
        self.root, self.config = root, config
        root.title("Thức Coffee")
        root.geometry("1120x700")
        root.minsize(980, 620)
        root.configure(bg=BG)
        self._style()
        self.conn = None
        self.role = None          # vai trò thật từ server
        self.role_key = None      # khóa dùng cho menu (KHACH_BAN / KHACH_TK)
        self.name = ""
        self.readonly = False
        self.notifications = []
        self.relogin = None
        self.panel = None
        self.reconnecting = False
        self.frame = None
        self.toast_var = tk.StringVar()
        self.toast = tk.Label(root, textvariable=self.toast_var, bg=DARK, fg="#fff", anchor="w", padx=20, pady=10,
                              font=(_F_BOLD, 11))
        self._toast_job = None
        self.show_login()
        self.pump()

    def _style(self):
        st = ttk.Style()
        try:
            st.theme_use("clam")
        except tk.TclError:
            pass
        st.configure(".", background=BG, foreground=FG, font=(_F, 10))
        st.configure("TFrame", background=BG)
        st.configure("TLabel", background=BG, foreground=FG)
        st.configure("TButton", padding=6)
        st.configure("Treeview", rowheight=26, font=(_F, 10))
        st.configure("Treeview.Heading", font=(_F, 10, "bold"))
        st.configure("Title.TLabel", font=(_F_BOLD, 20))
        # cây chức năng bên trái màn hình phân hệ
        st.configure("Nav.Treeview", background=_CARD, fieldbackground=_CARD, foreground=FG, rowheight=36,
                     font=(_F, 11), borderwidth=0, indent=14)
        st.map("Nav.Treeview", background=[("selected", ACCENT)], foreground=[("selected", "#FFFFFF")])
        st.configure("TSpinbox", arrowsize=14, padding=4)
        st.configure("TPanedwindow", background=BG)

    # ------------------------------------------------------------ mạng
    def call(self, msg_type, payload, cb=None):
        if self.conn is None or not self.conn.connected:
            if cb:
                cb({"type": "ERROR", "payload": {"code": "OFFLINE", "message": "Chưa kết nối tới server"}})
            return
        self.conn.send(msg_type, payload, cb)

    def pump(self):
        try:
            while self.conn is not None:
                try:
                    kind, msg = self.conn.inbox.get_nowait()
                except Exception:  # noqa: BLE001 (queue.Empty)
                    break
                if kind == "resp":
                    cb = self.conn.take_callback(msg.get("id"))
                    if cb:
                        cb(msg)
                elif kind == "push":
                    self.on_push(msg["type"], msg["payload"])
                elif kind == "closed":
                    self.on_closed()
        finally:
            self.root.after(50, self.pump)

    def on_push(self, t, p):
        if t == "FORCE_LOGOUT":
            messagebox.showwarning("Đã bị đăng xuất", p.get("reason", ""))
            self.logout()
            return
        if t in PUSH_TEXT:
            text = f"[{time.strftime('%H:%M:%S')}] {PUSH_TEXT[t](p)}"
            if t in KEEP_LOG:
                self.notifications.append((t, text))
            if t in TOAST_TYPES:
                self.show_toast(text, bad=(t == "ALERT_LATE_ORDER"))
        if self.panel is not None and self.panel.winfo_exists():
            self.panel.on_push(t, p)

    def show_toast(self, text, bad=False, ok=False):
        self.toast.configure(bg=_ERROR if bad else _SUCCESS if ok else DARK)
        self.toast_var.set(("⚠  " if bad else "✓  " if ok else "🔔  ") + text)
        if self.frame is not None and self.frame.winfo_exists():
            self.toast.pack(side="bottom", fill="x", before=self.frame)   # luôn chừa chỗ, không bị màn hình chính đè mất
        else:
            self.toast.pack(side="bottom", fill="x")
        self.root.bell()
        if self._toast_job:
            self.root.after_cancel(self._toast_job)
        self._toast_job = self.root.after(7000, self.toast.pack_forget)

    def on_closed(self):
        if self.relogin is None or self.reconnecting:
            return
        self.reconnecting = True
        self.show_toast("Mất kết nối tới server, đang thử kết nối lại...", bad=True)
        threading.Thread(target=self._reconnect, daemon=True).start()

    def _reconnect(self):
        host, port, use_ssl = self.conn_args
        while self.relogin is not None:
            time.sleep(3)
            try:
                c = Connection(host, port, use_ssl)
                c.connect()
            except OSError:
                continue
            self.root.after(0, lambda c=c: self._resume(c))
            return
        self.reconnecting = False

    def _resume(self, c):
        self.conn = c
        t, p = self.relogin

        def after_login(msg):
            self.reconnecting = False
            if msg["type"] == "ACK":
                self.call("SYNC_REQUEST", {}, lambda m: None)
                self.show_toast("Đã kết nối lại, dữ liệu được đồng bộ.", ok=True)
                if self.panel is not None and self.panel.winfo_exists():
                    self.panel.refresh()
            else:
                self.logout()
        c.send(t, p, after_login)

    def connect(self, host, port, use_ssl):
        if self.conn:
            self.conn.close()
        c = Connection(host, port, use_ssl)
        c.connect()
        self.conn, self.conn_args = c, (host, port, use_ssl)

    # ------------------------------------------------------------ màn hình
    def set_frame(self, f):
        if self.frame is not None:
            self.frame.destroy()
        self.frame = f
        self.panel = None
        f.pack(fill="both", expand=True)
        self.toast.pack_forget()

    def logout(self):
        self.relogin = None
        self.role = self.role_key = None
        self.notifications.clear()
        if self.conn:
            self.conn.close()
        self.conn = None
        self.show_login()

    def show_login(self):
        f = tk.Frame(self.root, bg=BG)
        self.set_frame(f)

        # ── cột trái: thương hiệu ──
        brand = tk.Frame(f, bg=_SIDEBAR, width=360)
        brand.pack(side="left", fill="y")
        brand.pack_propagate(False)
        mid = tk.Frame(brand, bg=_SIDEBAR)
        mid.place(relx=0.5, rely=0.45, anchor="center")
        tk.Label(mid, text="☕", bg=_SIDEBAR, fg=_GOLD, font=(_F, 54)).pack()
        tk.Label(mid, text="Thức Coffee", bg=_SIDEBAR, fg="#FFFFFF", font=(_F_BOLD, 28)).pack(pady=(4, 0))
        tk.Frame(mid, bg=_GOLD, height=2, width=60).pack(pady=12)
        tk.Label(mid, text="Hệ thống quản lý quán cà phê", bg=_SIDEBAR, fg=_GOLD, font=(_F, 12)).pack()
        tk.Label(brand, text="Kết nối qua TCP socket  ·  LAN và Internet", bg=_SIDEBAR, fg="#9C8472",
                 font=(_F, 9)).pack(side="bottom", pady=18)

        # ── cột phải: biểu mẫu đăng nhập ──
        right = tk.Frame(f, bg=BG)
        right.pack(side="left", fill="both", expand=True)
        card = tk.Frame(right, bg=_CARD, highlightbackground=_BORDER, highlightthickness=1, padx=34, pady=28)
        card.place(relx=0.5, rely=0.5, anchor="center")
        tk.Label(card, text="Đăng nhập", bg=_CARD, fg=FG, font=(_F_BOLD, 22), anchor="w").pack(fill="x")
        tk.Label(card, text="Nhập địa chỉ server rồi chọn loại tài khoản của bạn", bg=_CARD, fg=_SECONDARY,
                 font=(_F, 10), anchor="w").pack(fill="x", pady=(2, 8))

        self.host_var = tk.StringVar(value=self.config.get("server_address", "127.0.0.1"))
        _field(card, "ĐỊA CHỈ SERVER (IP xem trên màn hình server)", self.host_var)

        body = tk.Frame(card, bg=_CARD)
        tabs = _Tabs(card, body)
        tabs.pack(fill="x", pady=(16, 4))
        body.pack(fill="x")

        # --- nhân viên
        t1 = tk.Frame(body, bg=_CARD)
        self.u_var, self.p_var = tk.StringVar(), tk.StringVar()
        self.u_entry = _field(t1, "TÊN ĐĂNG NHẬP", self.u_var, on_enter=self.login_staff)
        _field(t1, "MẬT KHẨU", self.p_var, show="*", on_enter=self.login_staff)
        tk.Label(t1, text="Dành cho Nhân viên, Quản lý, Chủ quán và Admin", bg=_CARD, fg=_SECONDARY,
                 font=(_F, 9), anchor="w").pack(fill="x", pady=(8, 0))
        _accent_button(t1, "Đăng nhập", self.login_staff, large=True).pack(fill="x", pady=(14, 0))
        tabs.add("staff", "Nhân viên", t1)

        # --- khách tại quán
        t2 = tk.Frame(body, bg=_CARD)
        tk.Label(t2, text="CHỌN SỐ BÀN CỦA BẠN", bg=_CARD, fg=_SECONDARY, font=(_F, 9), anchor="w").pack(
            fill="x", pady=(10, 3))
        self.table_var = tk.IntVar(value=1)
        tk.Spinbox(t2, from_=1, to=99, textvariable=self.table_var, width=6, font=(_F, 16, "bold"), justify="center",
                   relief="flat", bd=0, bg=_CARD, fg=FG, buttonbackground=_HEADING_BG, highlightthickness=2,
                   highlightbackground=_BORDER, highlightcolor=ACCENT).pack(anchor="w", ipady=4)
        tk.Label(t2, text="Bạn sẽ gọi món trực tiếp từ bàn này.", bg=_CARD, fg=_SECONDARY, font=(_F, 9),
                 anchor="w").pack(fill="x", pady=(8, 0))
        _accent_button(t2, "Vào gọi món", self.login_guest, large=True).pack(fill="x", pady=(14, 0))
        tabs.add("guest", "Khách tại quán", t2)

        # --- khách đặt bàn
        t3 = tk.Frame(body, bg=_CARD)
        self.ph_var, self.cp_var = tk.StringVar(), tk.StringVar()
        _field(t3, "SỐ ĐIỆN THOẠI", self.ph_var, on_enter=self.login_customer)
        _field(t3, "MẬT KHẨU", self.cp_var, show="*", on_enter=self.login_customer)
        bar = tk.Frame(t3, bg=_CARD)
        bar.pack(fill="x", pady=(18, 0))
        bar.grid_columnconfigure((0, 1), weight=1, uniform="b")
        _subtle_button(bar, "Đăng ký", self.register).grid(row=0, column=0, sticky="ew", padx=(0, 6), ipady=4)
        _accent_button(bar, "Đăng nhập", self.login_customer, large=True).grid(row=0, column=1, sticky="ew",
                                                                              padx=(6, 0))
        tabs.add("customer", "Khách đặt bàn từ xa", t3)

        self.login_msg = tk.StringVar()
        msg = tk.Label(card, textvariable=self.login_msg, bg=_CARD, fg=_ERROR, wraplength=400, justify="left",
                       anchor="w", font=(_F, 10))
        msg.pack(fill="x", pady=(12, 0))
        self.login_msg.trace_add("write", lambda *a: msg.configure(
            fg=_SECONDARY if self.login_msg.get().startswith("Đang") else _ERROR))
        tabs.select("staff")
        self.u_entry.focus_set()

    def _login(self, port, use_ssl, msg_type, payload, role_key=None):
        try:
            self.connect(self.host_var.get().strip(), port, use_ssl)
        except OSError as e:
            self.login_msg.set(f"Không kết nối được tới server: {e}")
            return
        self.login_msg.set("Đang đăng nhập...")

        def done(msg):
            if msg["type"] != "ACK":
                self.login_msg.set(msg["payload"].get("message", "Đăng nhập thất bại"))
                return
            pl = msg["payload"]
            self.role = pl["role"]
            self.name = pl.get("name", "")
            self.table_id = pl.get("table_id")
            self.role_key = role_key or self.role
            self.relogin = (msg_type, payload)
            self.show_home()
        self.conn.send(msg_type, payload, done)

    def login_staff(self):
        self._login(self.config["port_lan"], False, "LOGIN", {"username": self.u_var.get().strip(), "password": self.p_var.get()})

    def login_guest(self):
        self._login(self.config["port_lan"], False, "GUEST_CONNECT", {"table_id": self.table_var.get()}, "KHACH_BAN")

    def login_customer(self):
        self._login(self.config["port_internet"], bool(self.config.get("internet_ssl")), "CUSTOMER_LOGIN",
                    {"phone": self.ph_var.get().strip(), "password": self.cp_var.get()}, "KHACH_TK")

    def register(self):
        data = ask_dialog(self.root, "Đăng ký tài khoản khách", [("full_name", "Họ tên", "text"),
                          ("phone", "Số điện thoại", "text"), ("password", "Mật khẩu (>= 6 ký tự)", "password")])
        if not data:
            return
        try:
            self.connect(self.host_var.get().strip(), self.config["port_internet"], bool(self.config.get("internet_ssl")))
        except OSError as e:
            self.login_msg.set(f"Không kết nối được tới server: {e}")
            return

        def done(msg):
            if msg["type"] == "ACK":
                self.ph_var.set(data["phone"])
                self.login_msg.set("")
                messagebox.showinfo("Đăng ký", "Đăng ký thành công. Hãy nhập mật khẩu và đăng nhập.")
            else:
                self.login_msg.set(msg["payload"].get("message", "Đăng ký thất bại"))
        self.conn.send("CUSTOMER_REGISTER", data, done)

    # ------------------------------------------------------------ màn hình chính (các phân hệ)
    def show_home(self):
        f = tk.Frame(self.root, bg=BG)
        self.set_frame(f)
        bar = _header_bar(f)
        tk.Label(bar, text="☕  Thức Coffee", bg=_SIDEBAR, fg=_GOLD, font=(_F_BOLD, 15)).pack(side="left", padx=24, pady=14)
        _ghost_button(bar, "Đăng xuất", self.logout).pack(side="right", padx=(10, 24))
        tk.Label(bar, text=f" {ROLE_TITLE.get(self.role_key, self.role_key)} ", bg=_GOLD, fg=_SIDEBAR,
                 font=(_F, 9, "bold"), padx=6, pady=2).pack(side="right")
        tk.Label(bar, text=self.name, bg=_SIDEBAR, fg="#FFFFFF", font=(_F_BOLD, 11)).pack(side="right", padx=12)

        body = tk.Frame(f, bg=BG, padx=32, pady=22)
        body.pack(fill="both", expand=True)
        tk.Label(body, text="Màn hình chính", bg=BG, fg=FG, font=(_F_BOLD, 22), anchor="w").pack(fill="x")
        mods = modules_for(self.role_key)
        sub = "Admin thấy tất cả phân hệ kèm trạng thái hoạt động." if self.role_key == "ADMIN" else "Chọn một phân hệ để bắt đầu."
        tk.Label(body, text=sub, bg=BG, fg=ACCENT, font=(_F, 11), anchor="w").pack(fill="x", pady=(2, 16))
        grid = tk.Frame(body, bg=BG)
        grid.pack(fill="x", anchor="n")
        cols = 4
        grid.grid_columnconfigure(tuple(range(cols)), weight=1, uniform="card")
        self.cards = {}
        for i, (code, name, funcs) in enumerate(mods):
            card = tk.Frame(grid, bg=_CARD, highlightbackground=_BORDER, highlightthickness=1, height=120, cursor="hand2")
            card.grid(row=i // cols, column=i % cols, padx=8, pady=8, sticky="ew")
            card.pack_propagate(False)
            tk.Frame(card, bg=ACCENT, width=5).pack(side="left", fill="y")
            inner = tk.Frame(card, bg=_CARD)
            inner.pack(side="left", fill="both", expand=True, padx=14, pady=10)
            tk.Label(inner, text=code, bg=_LIGHT_ACC, fg=ACCENT, font=(_F, 9, "bold"), padx=8, pady=1).pack(anchor="w")
            nm = tk.Label(inner, text=name, bg=_CARD, fg=FG, font=(_F_BOLD, 12), wraplength=170, justify="left", anchor="w")
            nm.pack(anchor="w", pady=(6, 0))
            st = tk.Label(inner, text="Đang kiểm tra..." if self.role_key == "ADMIN" else "Mở phân hệ  →", bg=_CARD,
                          fg=_SECONDARY, font=(_F, 9), anchor="w")
            st.pack(anchor="w", pady=(4, 0))
            self.cards[code] = st

            self._make_clickable(card, (card, inner, nm, st), lambda c=code, n=name, fl=funcs: self.open_module(c, n, fl))
        if self.role_key == "ADMIN":
            self._poll_status()

    def _make_clickable(self, card, tinted, command):
        """Cả thẻ phân hệ bấm được; rê chuột vào thì thẻ ngả màu kem và viền chuyển sang màu cà phê."""
        job = [None]

        def paint(on):
            if not card.winfo_exists():
                return
            for w in tinted:
                w.configure(bg=_CARD_HOVER if on else _CARD)
            card.configure(highlightbackground=ACCENT if on else _BORDER)

        def enter(_e):
            if job[0]:
                card.after_cancel(job[0])
                job[0] = None
            paint(True)

        def leave(_e):      # chuột đi từ thẻ sang chữ bên trong cũng sinh Leave, nên đợi một nhịp rồi mới tắt
            job[0] = card.after(40, lambda: paint(False))

        def walk(w):
            w.bind("<Button-1>", lambda e: command())
            w.bind("<Enter>", enter)
            w.bind("<Leave>", leave)
            for c in w.winfo_children():
                walk(c)
        walk(card)

    def _poll_status(self):
        if self.frame is None or not self.frame.winfo_exists() or not getattr(self, "cards", None):
            return
        if not any(w.winfo_exists() for w in self.cards.values()):
            return

        def done(msg):
            if msg["type"] != "ACK":
                return
            for r in msg["payload"]["rows"]:
                w = self.cards.get(r["code"])
                if w is not None and w.winfo_exists():
                    color = {"Hoạt động": "#1b7f3b", "Lỗi": "#b00020"}.get(r["status"], "#6b5a4c")
                    w.configure(text=f"● {r['status']} · {r['clients']} client", fg=color)
        self.call("ADMIN_STATUS", {}, done)
        self.root.after(5000, self._poll_status)

    # ------------------------------------------------------------ vào một phân hệ
    def open_module(self, code, name, funcs):
        self.readonly = (self.role_key == "ADMIN" and code != "PH01")
        f = tk.Frame(self.root, bg=BG)
        self.set_frame(f)
        bar = _header_bar(f)
        _ghost_button(bar, "←  Màn hình chính", self.show_home).pack(side="left", padx=(20, 14), pady=10)
        tk.Label(bar, text=f" {code} ", bg=_GOLD, fg=_SIDEBAR, font=(_F, 10, "bold"), padx=6, pady=2).pack(side="left")
        tk.Label(bar, text=name, bg=_SIDEBAR, fg="#FFFFFF", font=(_F_BOLD, 15)).pack(side="left", padx=12)
        if self.readonly:
            tk.Label(bar, text="  Chế độ giám sát (chỉ xem)  ", bg=_ERROR, fg="#FFFFFF", font=(_F, 9, "bold"),
                     pady=3).pack(side="right", padx=20)
        main = tk.Frame(f, bg=BG, padx=16, pady=14)
        main.pack(fill="both", expand=True)
        body = ttk.PanedWindow(main, orient="horizontal")
        body.pack(fill="both", expand=True)
        left = tk.Frame(body, bg=_CARD, highlightbackground=_BORDER, highlightthickness=1)
        right = ttk.Frame(body, padding=(14, 0, 0, 0))
        body.add(left, weight=0)
        body.add(right, weight=1)
        tree = ttk.Treeview(left, show="tree", selectmode="browse", height=24, style="Nav.Treeview")
        tree.column("#0", width=290)
        tree.tag_configure("group", font=(_F, 10, "bold"), foreground=ACCENT, background="#FBF7F2")
        tree.pack(fill="both", expand=True, padx=1, pady=1)
        factories, first = {}, None
        for fn, cons in funcs:
            pid = tree.insert("", "end", text=fn.upper(), open=True, tags=("group",))
            for label, factory in cons:
                iid = tree.insert(pid, "end", text="   " + label)
                factories[iid] = (label, factory)
                first = first or iid

        def show(_=None):
            sel = tree.selection()
            if not sel or sel[0] not in factories:
                return
            label, factory = factories[sel[0]]
            for w in right.winfo_children():
                w.destroy()
            tk.Label(right, text=label, bg=BG, fg=FG, font=(_F_BOLD, 17), anchor="w").pack(fill="x")
            tk.Frame(right, bg=_GOLD, height=2).pack(fill="x", pady=(4, 10))
            self.panel = factory(right, self)
            self.panel.pack(fill="both", expand=True)
        tree.bind("<<TreeviewSelect>>", show)
        if first:
            tree.selection_set(first)


def run(config):
    root = tk.Tk()
    App(root, config)
    root.mainloop()

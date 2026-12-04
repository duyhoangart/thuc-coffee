"""Lõi server: Session, đăng ký handler, phân quyền, điều phối message."""
import logging
import os
import threading
import time
import traceback
from collections import deque

from protocol.messages import MessageStream

log = logging.getLogger("thuccoffee")

PUBLIC = None   # không cần đăng nhập
ANY = "*"       # mọi vai trò đã đăng nhập
HANDLERS = {}   # type -> (hàm, phân hệ, roles)

# Cổng Internet chỉ nhận các message này (FR-26, A3.6)
INTERNET_TYPES = {
    "CUSTOMER_REGISTER", "CUSTOMER_LOGIN", "RESERVATION_CREATE", "RESERVATION_CANCEL",
    "RESERVATION_MY", "SYNC_REQUEST",
}


# Các gói tin lặp đi lặp lại (heartbeat, từng mảnh file) chỉ ghi log ở mức DEBUG để log không bị ngập
QUIET_TYPES = {"PING", "PONG", "FILE_CHUNK", "FILE_READ"}


class ServerError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code
        self.message = message


def handler(msg_type, module, roles=ANY):
    """Đăng ký hàm xử lý cho một loại message thuộc một phân hệ."""
    def deco(fn):
        HANDLERS[msg_type] = (fn, module, roles)
        return fn
    return deco


class Session:
    _next = 1
    _lock = threading.Lock()

    def __init__(self, sock, addr, channel):
        with Session._lock:
            self.id = Session._next
            Session._next += 1
        self.sock = sock
        self.stream = MessageStream(sock)
        self.addr = addr
        self.ip = addr[0] if addr else "?"
        self.port = addr[1] if addr and len(addr) > 1 else 0
        try:
            self.local_addr = sock.getsockname()[:2]     # socket phía server đang phục vụ client này
        except OSError:
            self.local_addr = ("?", 0)
        self.channel = channel          # "lan" | "internet"
        self.role = None
        self.user_id = None             # staff.id
        self.customer_id = None         # customers.id
        self.table_id = None            # khách tại quán
        self.name = ""
        self.connected_at = time.time()
        self.last_seen = time.time()
        self.alive = True
        self.packets_in = self.packets_out = 0
        self.bytes_in = self.bytes_out = 0
        self.transfers = {}             # file đang nhận dở: id -> {"fh", "tmp", ...}

    @property
    def peer(self):
        """Địa chỉ socket của client dạng ip:port."""
        return f"{self.ip}:{self.port}"

    @property
    def served_via(self):
        """Địa chỉ socket phía server đang phục vụ phiên này, dạng ip:port."""
        return f"{self.local_addr[0]}:{self.local_addr[1]}"

    def push(self, msg_type, payload=None, req_id=None, quiet=False):
        if not self.alive:
            return
        try:
            n = self.stream.send(msg_type, payload, req_id)
        except OSError:
            self.close()
            return
        self.packets_out += 1
        self.bytes_out += n
        log.log(logging.DEBUG if quiet or msg_type in QUIET_TYPES else logging.INFO,
                "→ #%s %s | %s | %d byte", self.id, self.peer, msg_type, n)

    def abort_transfers(self):
        """Hủy các file nhận dở (client rớt mạng giữa chừng): đóng và xóa tệp tạm."""
        for t in list(self.transfers.values()):
            try:
                t["fh"].close()
            except OSError:
                pass
            try:
                os.remove(t["tmp"])
            except OSError:
                pass
        self.transfers.clear()

    def close(self):
        self.alive = False
        self.abort_transfers()
        try:
            self.sock.shutdown(2)
        except OSError:
            pass
        try:
            self.sock.close()
        except OSError:
            pass


class Context:
    """Trạng thái dùng chung của server."""

    def __init__(self, db, config):
        self.db = db
        self.config = config
        self.sessions = {}
        self.lock = threading.RLock()
        self.started_at = time.time()
        self.rejected = deque(maxlen=200)       # yêu cầu bị từ chối (A3.5)
        self.blocked_ips = set()
        self.errors = {}                        # phân hệ -> deque thời điểm lỗi
        self.activity = {}                      # phân hệ -> lần hoạt động cuối
        self.alerted = {}                       # order_id -> thời điểm đã cảnh báo trễ
        self.listeners = []                     # socket đang nghe: {"channel", "bind", "port", "ssl"}
        self.server_ips = []                    # các địa chỉ IP của máy chủ (hiển thị cho Admin/client)

    # ---- quản lý session ----
    def add(self, s):
        with self.lock:
            self.sessions[s.id] = s

    def remove(self, s):
        with self.lock:
            self.sessions.pop(s.id, None)
        s.close()

    def online(self, roles=None, where=None):
        with self.lock:
            out = list(self.sessions.values())
        return [s for s in out if s.alive and s.role and (roles is None or s.role in roles)
                and (where is None or where(s))]

    def push(self, roles, msg_type, payload=None, where=None):
        for s in self.online(roles, where):
            s.push(msg_type, payload)

    def note_error(self, module):
        self.errors.setdefault(module, deque(maxlen=50)).append(time.time())

    def recent_errors(self, module, seconds=300):
        now = time.time()
        return sum(1 for t in self.errors.get(module, ()) if now - t <= seconds)


def dispatch(ctx, s, msg):
    t = msg.get("type")
    rid = msg.get("id")
    p = msg.get("payload") or {}
    if t == "PONG":
        return
    if t == "PING":
        s.push("PONG", {}, rid)
        return

    quiet = t in QUIET_TYPES

    def reject(code, text):
        ctx.rejected.append({"time": time.time(), "ip": s.ip, "session": s.id, "role": s.role or "-",
                             "type": t, "code": code})
        s.push("ERROR", {"code": code, "message": text}, rid)

    entry = HANDLERS.get(t)
    if entry is None:
        return reject("UNKNOWN_TYPE", f"Không có loại message {t}")
    fn, module, roles = entry
    if s.channel == "internet" and t not in INTERNET_TYPES:
        return reject("FORBIDDEN", "Cổng Internet chỉ phục vụ đặt bàn")
    if roles is not PUBLIC:
        if s.role is None:
            return reject("NOT_LOGGED_IN", "Cần đăng nhập trước")
        if roles != ANY and s.role not in roles:
            return reject("FORBIDDEN", "Vai trò của bạn không có quyền thực hiện thao tác này")
    ctx.activity[module] = time.time()
    try:
        result = fn(ctx, s, p)
        s.push("ACK", result if result is not None else {}, rid, quiet=quiet)
    except ServerError as e:
        s.push("ERROR", {"code": e.code, "message": e.message}, rid, quiet=quiet)
    except Exception:  # noqa: BLE001
        log.error("Lỗi xử lý %s:\n%s", t, traceback.format_exc())
        ctx.note_error(module)
        s.push("ERROR", {"code": "INTERNAL", "message": "Lỗi hệ thống, vui lòng thử lại"}, rid)


def serve_client(ctx, sock, addr, channel):
    s = Session(sock, addr, channel)
    if s.ip in ctx.blocked_ips:
        log.warning("Từ chối kết nối từ IP bị chặn %s", s.ip)
        s.close()
        return
    ctx.add(s)
    log.info("Kết nối #%s: client %s → socket server %s (kênh %s)", s.id, s.peer, s.served_via, channel)
    try:
        while s.alive:
            msg = s.stream.recv()
            if msg is None:
                break
            s.last_seen = time.time()
            s.packets_in += 1
            s.bytes_in += s.stream.last_len
            log.log(logging.DEBUG if msg.get("type") in QUIET_TYPES else logging.INFO,
                    "← #%s %s | %s | %d byte", s.id, s.peer, msg.get("type"), s.stream.last_len)
            dispatch(ctx, s, msg)
    except ValueError as e:
        # Gói tin không phải JSON theo giao thức của server (ví dụ có ai đó gửi yêu cầu HTTP vào cổng này)
        log.warning("Gói tin sai định dạng từ #%s %s, ngắt kết nối: %s", s.id, s.peer, e)
    except OSError as e:
        log.info("Ngắt #%s %s: %s", s.id, s.peer, e)
    finally:
        ctx.remove(s)
        log.info("Đóng kết nối #%s %s sau %.0f giây: nhận %d gói/%d byte, gửi %d gói/%d byte",
                 s.id, s.peer, time.time() - s.connected_at, s.packets_in, s.bytes_in, s.packets_out, s.bytes_out)


# Phụ trách: Vương (Controller lõi) - phân quyền, điều phối message
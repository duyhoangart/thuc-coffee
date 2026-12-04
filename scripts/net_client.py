"""Client dòng lệnh để thử server bằng TCP socket: gửi chuỗi, gửi/nhận file.

Chạy từ thư mục gốc dự án (server phải đang chạy bằng `python run_server.py`):

  python scripts/net_client.py info
  python scripts/net_client.py text "xin chào thức coffee"
  python scripts/net_client.py put duong/dan/file.pdf
  python scripts/net_client.py ls
  python scripts/net_client.py get file.pdf -o file_tai_ve.pdf

Thêm --host <IP server> --port <cổng> nếu server ở máy khác. Lệnh put/ls/get cần đăng nhập
(mặc định dùng tài khoản mẫu admin/admin123, đổi bằng --user/--password).
"""
import argparse
import base64
import hashlib
import json
import os
import socket
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from protocol.messages import MessageStream  # noqa: E402


class Link:
    def __init__(self, host, port):
        self.sock = socket.create_connection((host, port), timeout=10)
        self.stream = MessageStream(self.sock)
        self.n = 0
        me, srv = self.sock.getsockname(), self.sock.getpeername()
        print(f"[socket client] {me[0]}:{me[1]}  →  [socket server] {srv[0]}:{srv[1]}")

    def call(self, msg_type, **payload):
        self.n += 1
        self.stream.send(msg_type, payload, self.n)
        while True:
            m = self.stream.recv()
            if m is None:
                raise ConnectionError("Server đã đóng kết nối")
            if m["type"] == "PING":
                self.stream.send("PONG", {})
            elif m.get("id") == self.n:
                if m["type"] == "ERROR":
                    raise RuntimeError(f"{m['payload']['code']}: {m['payload']['message']}")
                return m["payload"]

    def login(self, user, password):
        r = self.call("LOGIN", username=user, password=password)
        print(f"Đã đăng nhập: {r['name']} ({r['role']})")


def show(d):
    print(json.dumps(d, ensure_ascii=False, indent=2))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=5000)
    ap.add_argument("--user", default="admin")
    ap.add_argument("--password", default="admin123")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("info")
    t = sub.add_parser("text"); t.add_argument("text")
    pu = sub.add_parser("put"); pu.add_argument("path")
    sub.add_parser("ls")
    g = sub.add_parser("get"); g.add_argument("name"); g.add_argument("-o", "--out")
    a = ap.parse_args()

    link = Link(a.host, a.port)
    if a.cmd == "info":
        show(link.call("SERVER_INFO"))
    elif a.cmd == "text":
        show(link.call("TEXT_PACKET", text=a.text))
    elif a.cmd == "put":
        link.login(a.user, a.password)
        with open(a.path, "rb") as f:
            raw = f.read()
        begin = link.call("FILE_UPLOAD_BEGIN", name=os.path.basename(a.path), size=len(raw))
        step = begin["chunk_size"]
        for seq, i in enumerate(range(0, len(raw), step)):
            link.call("FILE_CHUNK", transfer_id=begin["transfer_id"], seq=seq,
                      data=base64.b64encode(raw[i:i + step]).decode("ascii"))
        show(link.call("FILE_UPLOAD_END", transfer_id=begin["transfer_id"], sha256=hashlib.sha256(raw).hexdigest()))
    elif a.cmd == "ls":
        link.login(a.user, a.password)
        for r in link.call("FILE_LIST")["rows"]:
            print(f"{r['size']:>10} byte  {r['modified']}  {r['name']}")
    elif a.cmd == "get":
        link.login(a.user, a.password)
        out, offset, buf = a.out or a.name, 0, bytearray()
        while True:
            r = link.call("FILE_READ", name=a.name, offset=offset)
            buf += base64.b64decode(r["data"])
            offset += r["length"]
            if r["eof"]:
                break
        if hashlib.sha256(buf).hexdigest() != r["sha256"]:
            sys.exit("SHA-256 không khớp, file tải về bị lỗi")
        with open(out, "wb") as f:
            f.write(buf)
        print(f"Đã tải {len(buf)} byte về {out} (SHA-256 khớp)")


if __name__ == "__main__":
    main()

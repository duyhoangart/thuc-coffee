"""Kiểm thử tầng mạng: IP/socket, gói tin chuỗi, gói tin file, không nói chuyện HTTP.
Chạy:  python -m unittest tests.test_network -v
"""
import base64
import hashlib
import os
import socket
import tempfile
import time
import unittest

from database.db import Database
from server import server as srv
from tests.test_workflow import Client, free_port


def upload(c, name, raw, chunk=48 * 1024, sha=None):
    b = c.ok("FILE_UPLOAD_BEGIN", name=name, size=len(raw))
    for seq, i in enumerate(range(0, len(raw), chunk)):
        c.ok("FILE_CHUNK", transfer_id=b["transfer_id"], seq=seq, data=base64.b64encode(raw[i:i + chunk]).decode())
    return b["transfer_id"], sha or hashlib.sha256(raw).hexdigest()


class TestNetwork(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        cls.lan, cls.net = free_port(), free_port()
        cls.cfg = {"host": "127.0.0.1", "port_lan": cls.lan, "port_internet": cls.net, "ssl_enabled": False,
                   "db_path": os.path.join(cls.tmp, "t.db"), "upload_dir": os.path.join(cls.tmp, "up"),
                   "max_file_mb": 1, "late_scan_sec": 5}
        cls.ctx, cls.stop = srv.start(cls.cfg, Database(cls.cfg["db_path"]))
        time.sleep(0.2)

    @classmethod
    def tearDownClass(cls):
        cls.stop()

    def login(self):
        c = Client(self.lan)
        c.ok("LOGIN", username="admin", password="admin123")
        return c

    def test_ip_va_socket(self):
        c = Client(self.lan)
        info = c.ok("SERVER_INFO")
        self.assertIn("127.0.0.1", info["ips"])
        self.assertEqual({l["port"] for l in info["listeners"]}, {self.lan, self.net})
        self.assertEqual(info["served_via"], f"127.0.0.1:{self.lan}")
        self.assertEqual(info["your_addr"], f"127.0.0.1:{c.sock.getsockname()[1]}")

    def test_goi_tin_chuoi(self):
        r = Client(self.lan).ok("TEXT_PACKET", text="xin chào thức coffee")
        self.assertEqual((r["chars"], r["words"], r["upper"]), (20, 4, "XIN CHÀO THỨC COFFEE"))
        self.assertEqual(Client(self.lan).err("TEXT_PACKET", text="   "), "BAD_REQUEST")

    def test_goi_tin_file_nhieu_manh(self):
        c = self.login()
        raw = os.urandom(150_000)                       # 4 mảnh 48 KB
        tid, sha = upload(c, "anh.bin", raw)
        r = c.ok("FILE_UPLOAD_END", transfer_id=tid, sha256=sha)
        self.assertEqual((r["size"], r["sha256"], r["kind"]), (150_000, sha, "nhị phân"))
        self.assertIn("anh.bin", [x["name"] for x in c.ok("FILE_LIST")["rows"]])
        got, off = b"", 0
        while True:
            m = c.ok("FILE_READ", name=r["saved_as"], offset=off)
            got += base64.b64decode(m["data"])
            off += m["length"]
            if m["eof"]:
                break
        self.assertEqual(got, raw)
        self.assertEqual(m["sha256"], sha)

    def test_file_van_ban_duoc_xu_ly(self):
        c = self.login()
        raw = "Cà phê sữa\nTrà đào cam sả\n".encode("utf-8")
        tid, sha = upload(c, "menu.txt", raw)
        r = c.ok("FILE_UPLOAD_END", transfer_id=tid, sha256=sha)
        self.assertEqual((r["kind"], r["lines"], r["words"]), ("văn bản", 2, 7))

    def test_file_loi_va_an_toan(self):
        c = self.login()
        tid, _ = upload(c, "sai.bin", b"abc")
        self.assertEqual(c.err("FILE_UPLOAD_END", transfer_id=tid, sha256="0" * 64), "CHECKSUM")
        self.assertEqual(c.err("FILE_UPLOAD_BEGIN", name="to.bin", size=2 * 1024 * 1024), "TOO_LARGE")
        tid, sha = upload(c, "../../evil.txt", b"x")            # chặn path traversal
        self.assertEqual(c.ok("FILE_UPLOAD_END", transfer_id=tid, sha256=sha)["saved_as"], "evil.txt")
        self.assertTrue(os.path.isfile(os.path.join(self.cfg["upload_dir"], "evil.txt")))
        self.assertEqual(c.err("FILE_READ", name="../../etc/passwd"), "NOT_FOUND")
        b = c.ok("FILE_UPLOAD_BEGIN", name="thieu.bin", size=10)  # chưa gửi đủ byte
        self.assertEqual(c.err("FILE_UPLOAD_END", transfer_id=b["transfer_id"]), "BAD_STATE")

    def test_phan_quyen_file(self):
        self.assertEqual(Client(self.lan).err("FILE_LIST"), "NOT_LOGGED_IN")
        net = Client(self.net)
        self.assertEqual(net.err("TEXT_PACKET", text="hi"), "FORBIDDEN")
        self.assertEqual(net.err("SERVER_INFO"), "FORBIDDEN")

    def test_rot_mang_giua_chung_xoa_file_tam(self):
        c = self.login()
        c.ok("FILE_UPLOAD_BEGIN", name="dang.bin", size=100)
        partial = os.path.join(self.cfg["upload_dir"], ".partial")
        self.assertTrue(os.listdir(partial))
        c.sock.close()
        time.sleep(0.5)
        self.assertEqual(os.listdir(partial), [])

    def test_khong_noi_http(self):
        s = socket.create_connection(("127.0.0.1", self.lan), timeout=3)
        s.sendall(b"GET / HTTP/1.1\r\nHost: x\r\n\r\n")
        self.assertEqual(s.recv(1024), b"")             # server đóng kết nối, không trả HTTP/1.1 200
        s.close()


if __name__ == "__main__":
    unittest.main()

"""Gói tin qua TCP socket: chuỗi và file. Thuộc PH01. Không dùng HTTP/HTTPS/API.

Chuỗi : TEXT_PACKET {text}                 -> server xử lý, trả kết quả.
File  : FILE_UPLOAD_BEGIN {name, size}     -> mở phiên nhận file, trả transfer_id
        FILE_CHUNK {transfer_id, seq, data(base64)}   (lặp lại, mỗi mảnh <= file_chunk_kb)
        FILE_UPLOAD_END {transfer_id, sha256}         -> kiểm tra, lưu, xử lý, trả kết quả
        FILE_LIST                          -> danh sách file đã lưu
        FILE_READ {name, offset, length}   -> tải về từng mảnh (base64), có eof/sha256 ở mảnh cuối
Tất cả đi trên cùng kết nối TCP với các message khác. File được cắt mảnh nên không bị giới hạn bởi
độ dài 1 dòng JSON. Chỉ cổng LAN nhận các gói này (cổng Internet chỉ phục vụ đặt bàn).
"""
import base64
import binascii
import hashlib
import os
import re
import socket
import threading
import time
import uuid

from server.core import ANY, PUBLIC, ServerError, handler
from server.services import fmt_dt, need, to_int

MAX_TEXT = 10_000           # số ký tự tối đa của một gói chuỗi
MAX_TRANSFERS = 3           # số file một client được nhận song song
ANALYSE_LIMIT = 5 * 1024 * 1024
_save_lock = threading.Lock()


def _settings(ctx):
    c = ctx.config
    return {"dir": c.get("upload_dir", "data/uploads"),
            "max": int(c.get("max_file_mb", 20)) * 1024 * 1024,
            "chunk": int(c.get("file_chunk_kb", 48)) * 1024}


def _clean_name(name):
    """Chỉ lấy tên file (chặn ../ và đường dẫn), bỏ ký tự lạ, giới hạn độ dài."""
    name = os.path.basename(str(name).replace("\\", "/")).strip()
    name = re.sub(r"[^\w.\- ()]", "_", name).lstrip(". ")
    stem, ext = os.path.splitext(name)
    name = stem[:80] + ext[:20]
    if not name.strip("._ "):
        raise ServerError("BAD_REQUEST", "Tên file không hợp lệ")
    return name


def _unique_path(folder, name):
    stem, ext = os.path.splitext(name)
    path, n = os.path.join(folder, name), 1
    while os.path.exists(path):
        path = os.path.join(folder, f"{stem}_{n}{ext}")
        n += 1
    return path


def _drop(s, tid):
    """Hủy một phiên nhận file: đóng và xóa tệp tạm."""
    t = s.transfers.pop(tid, None)
    if t:
        try:
            t["fh"].close()
        except OSError:
            pass
        try:
            os.remove(t["tmp"])
        except OSError:
            pass


def _get_transfer(s, p):
    need(p, "transfer_id")
    t = s.transfers.get(str(p["transfer_id"]))
    if not t:
        raise ServerError("NOT_FOUND", "Phiên gửi file không tồn tại hoặc đã kết thúc")
    return str(p["transfer_id"]), t


def _analyse(path, size):
    """Xử lý nội dung file: nếu là văn bản UTF-8 thì đếm dòng/từ/ký tự, ngược lại coi là nhị phân."""
    if size > ANALYSE_LIMIT:
        return {"kind": "lớn (không phân tích)"}
    with open(path, "rb") as f:
        raw = f.read()
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return {"kind": "nhị phân"}
    return {"kind": "văn bản", "lines": len(text.splitlines()), "words": len(text.split()), "chars": len(text)}


# ------------------------------------------------------------------ gói tin chuỗi
@handler("TEXT_PACKET", "PH01", PUBLIC)
def text_packet(ctx, s, p):
    """Nhận một chuỗi từ client, xử lý và trả kết quả."""
    text = p.get("text")
    if not isinstance(text, str) or not text.strip():
        raise ServerError("BAD_REQUEST", "Gói tin chuỗi rỗng")
    if len(text) > MAX_TEXT:
        raise ServerError("BAD_REQUEST", f"Chuỗi quá dài (tối đa {MAX_TEXT} ký tự)")
    return {"received": text, "chars": len(text), "bytes": len(text.encode("utf-8")),
            "words": len(text.split()), "upper": text.upper(),
            "from": s.peer, "served_by": s.served_via, "server_time": time.time()}


@handler("SERVER_INFO", "PH01", PUBLIC)
def server_info(ctx, s, p):
    """Cho client biết địa chỉ IP/socket của server và socket đang phục vụ chính phiên này."""
    return {"hostname": socket.gethostname(), "ips": ctx.server_ips, "listeners": ctx.listeners,
            "your_addr": s.peer, "served_via": s.served_via, "channel": s.channel,
            "server_time": time.time()}


# ------------------------------------------------------------------ gói tin file: nhận
@handler("FILE_UPLOAD_BEGIN", "PH01", ANY)
def file_upload_begin(ctx, s, p):
    cfg = _settings(ctx)
    need(p, "name", "size")
    name = _clean_name(p["name"])
    size = to_int(p["size"], "Kích thước", 0)
    if size > cfg["max"]:
        raise ServerError("TOO_LARGE", f"File vượt giới hạn {cfg['max'] // 1024 // 1024} MB")
    if len(s.transfers) >= MAX_TRANSFERS:
        raise ServerError("BUSY", "Đang nhận quá nhiều file cùng lúc")
    partial = os.path.join(cfg["dir"], ".partial")
    os.makedirs(partial, exist_ok=True)
    tid = uuid.uuid4().hex[:8]
    tmp = os.path.join(partial, f"s{s.id}_{tid}.part")
    s.transfers[tid] = {"name": name, "size": size, "received": 0, "seq": 0, "tmp": tmp,
                        "fh": open(tmp, "wb"), "sha": hashlib.sha256(), "started": time.time()}
    return {"transfer_id": tid, "name": name, "chunk_size": cfg["chunk"], "max_size": cfg["max"]}


@handler("FILE_CHUNK", "PH01", ANY)
def file_chunk(ctx, s, p):
    tid, t = _get_transfer(s, p)
    need(p, "data")
    seq = p.get("seq", t["seq"])
    if seq != t["seq"]:
        _drop(s, tid)
        raise ServerError("BAD_STATE", f"Sai thứ tự mảnh: cần {t['seq']}, nhận {seq}")
    try:
        data = base64.b64decode(p["data"], validate=True)
    except (binascii.Error, ValueError, TypeError):
        _drop(s, tid)
        raise ServerError("BAD_REQUEST", "Dữ liệu mảnh không phải base64 hợp lệ")
    if t["received"] + len(data) > t["size"]:
        _drop(s, tid)
        raise ServerError("BAD_REQUEST", "Dữ liệu nhận được nhiều hơn kích thước đã khai báo")
    t["fh"].write(data)
    t["sha"].update(data)
    t["received"] += len(data)
    t["seq"] += 1
    return {"received": t["received"], "seq": t["seq"]}


@handler("FILE_UPLOAD_END", "PH01", ANY)
def file_upload_end(ctx, s, p):
    tid, t = _get_transfer(s, p)
    cfg = _settings(ctx)
    t["fh"].close()
    digest = t["sha"].hexdigest()
    problem = None
    if t["received"] != t["size"]:
        problem = ("BAD_STATE", f"Mới nhận {t['received']}/{t['size']} byte")
    elif p.get("sha256") and str(p["sha256"]).lower() != digest:
        problem = ("CHECKSUM", "Mã SHA-256 không khớp, file bị lỗi khi truyền")
    if problem:
        _drop(s, tid)
        raise ServerError(*problem)
    with _save_lock:
        dest = _unique_path(cfg["dir"], t["name"])
        os.replace(t["tmp"], dest)
    s.transfers.pop(tid, None)
    result = {"saved_as": os.path.basename(dest), "size": t["size"], "sha256": digest,
              "from": s.peer, "seconds": round(time.time() - t["started"], 3)}
    result.update(_analyse(dest, t["size"]))
    return result


# ------------------------------------------------------------------ gói tin file: gửi về
@handler("FILE_LIST", "PH01", ANY)
def file_list(ctx, s, p):
    folder = _settings(ctx)["dir"]
    os.makedirs(folder, exist_ok=True)
    rows = []
    for n in os.listdir(folder):
        path = os.path.join(folder, n)
        if n.startswith(".") or not os.path.isfile(path):
            continue
        st = os.stat(path)
        rows.append({"name": n, "size": st.st_size, "modified": fmt_dt(st.st_mtime), "_t": st.st_mtime})
    rows.sort(key=lambda r: r["_t"], reverse=True)
    for r in rows:
        del r["_t"]
    return {"rows": rows}


@handler("FILE_READ", "PH01", ANY)
def file_read(ctx, s, p):
    cfg = _settings(ctx)
    need(p, "name")
    path = os.path.join(cfg["dir"], _clean_name(p["name"]))
    if not os.path.isfile(path):
        raise ServerError("NOT_FOUND", "Không tìm thấy file")
    size = os.path.getsize(path)
    offset = to_int(p.get("offset", 0), "offset", 0)
    length = min(to_int(p.get("length", cfg["chunk"]), "length", 1), cfg["chunk"])
    with open(path, "rb") as f:
        f.seek(offset)
        data = f.read(length)
    eof = offset + len(data) >= size
    out = {"name": os.path.basename(path), "size": size, "offset": offset, "length": len(data),
           "eof": eof, "data": base64.b64encode(data).decode("ascii")}
    if eof:
        with open(path, "rb") as f:
            out["sha256"] = hashlib.sha256(f.read()).hexdigest()
    return out

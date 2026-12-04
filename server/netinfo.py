"""Thông tin mạng của máy chủ: địa chỉ IP và socket đang phục vụ."""
import socket


def local_ips():
    """Các địa chỉ IPv4 mà client trong LAN có thể dùng để kết nối tới máy này."""
    ips = []
    try:
        # IP của card mạng đang dùng để ra mạng. UDP connect chỉ chọn route, không gửi gói tin nào.
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.0.2.1", 9))        # 192.0.2.0/24 là dải dành riêng để thử, không có thật
            ips.append(s.getsockname()[0])
    except OSError:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ips.append(info[4][0])
    except OSError:
        pass
    ips.append("127.0.0.1")
    seen, out = set(), []
    for ip in ips:
        if ip not in seen:
            seen.add(ip)
            out.append(ip)
    return out


def listener_info(sock, channel, use_ssl):
    """Mô tả một socket đang nghe: kênh, địa chỉ bind, cổng, có bọc TLS hay không."""
    host, port = sock.getsockname()[:2]
    return {"channel": channel, "bind": host, "port": port, "ssl": bool(use_ssl),
            "proto": "TCP+TLS" if use_ssl else "TCP"}


def primary_ip():
    """IP của card mạng đang dùng để ra mạng (thường là Wi-Fi/Ethernet chính); None nếu không xác định được."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.0.2.1", 9))
            return s.getsockname()[0]
    except OSError:
        return None


def describe_ip(ip, primary=None):
    """Trả (loại mạng, client nào nhập IP này) để người vận hành nhìn là biết dùng IP nào cho máy nào."""
    p = [int(x) for x in ip.split(".") if x.isdigit()]
    a, b = (p + [0, 0])[:2]
    if a == 127:
        return "Localhost (nội bộ máy này)", "Client chạy ngay trên máy chủ"
    if a == 169 and b == 254:
        return "Địa chỉ tự cấp (APIPA)", "Thường không dùng được"
    if a == 192 and b == 168 and p[2:3] == [56]:
        return "VirtualBox host-only", "Máy ảo VirtualBox trên máy chủ"
    if a == 26:
        return "Radmin VPN", "Máy cùng phòng Radmin VPN"
    if a == 25:
        return "Hamachi VPN", "Máy cùng mạng Hamachi"
    if a == 100 and 64 <= b <= 127:
        return "Tailscale / CGNAT", "Máy cùng mạng Tailscale"
    if a == 172 and 16 <= b <= 31:
        return "Mạng ảo (WSL/Docker/Hyper-V)", "Máy ảo/WSL trên máy chủ"
    if ip == primary and (a == 10 or (a == 192 and b == 168)):
        return "Wi-Fi / Ethernet (mạng chính)", "Máy khác cùng Wi-Fi/LAN"
    if a == 10 or (a == 192 and b == 168):
        return "Mạng nội bộ (LAN)", "Máy cùng mạng LAN này"
    return "IP công cộng / khác", "Máy ngoài Internet (cần mở cổng router)"


_CHANNEL_NOTE = {"lan": "Nhân viên, khách tại quán", "internet": "Khách đặt bàn từ xa"}


def _reachable_ips(ips, listeners):
    """IP mà client có thể dùng: nếu có socket nghe 0.0.0.0 thì mọi IP của máy, ngược lại chỉ các IP đã bind."""
    if any(l["bind"] == "0.0.0.0" for l in listeners):
        return list(ips)
    out = []
    for l in listeners:
        if l["bind"] not in out:
            out.append(l["bind"])
    return out


def banner_lines(hostname, ips, listeners, primary=None):
    """Các dòng hiển thị khi server khởi động: cổng đang mở + bảng IP nào dùng cho máy nào."""
    w = 78
    thick, thin = "═" * w, "─" * w
    primary = primary if primary is not None else primary_ip()
    lines = [thick, "  SERVER THỨC COFFEE  ·  TCP SOCKET", thick,
             f"  Máy chủ : {hostname}", "",
             "  CỔNG ĐANG MỞ", "  " + thin[:w - 2]]
    for l in listeners:
        proto = l["proto"] if l["ssl"] else "TCP (không mã hóa)" if l["channel"] == "internet" else "TCP"
        lines.append(f"  Cổng {l['port']:<8}{l['channel'].upper():<10}{proto:<20}{_CHANNEL_NOTE.get(l['channel'], '')}")
    lines += ["", '  NHẬP IP NÀO VÀO Ô "Địa chỉ server" Ở CLIENT?', "  " + thin[:w - 2],
              f"  {'Địa chỉ IP':<17}{'Thuộc mạng':<32}Máy nào dùng IP này", ]
    for ip in _reachable_ips(ips, listeners):
        kind, who = describe_ip(ip, primary)
        lines.append(f"  {ip:<17}{kind:<32}{who}")
    ports = " · ".join(f"{l['channel'].upper()} {l['port']}" for l in listeners)
    lines += ["", f"  Client chỉ nhập IP, cổng tự chọn theo loại đăng nhập ({ports}).",
              "  Gói tin  : chuỗi (TEXT_PACKET) và file (FILE_UPLOAD_*, FILE_READ) qua cùng 1 kết nối",
              "  Định dạng: mỗi gói là 1 dòng JSON UTF-8 kết thúc bằng '\\n' trên TCP", thick]
    return lines

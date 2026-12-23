from __future__ import annotations

import base64
import io
import os
import re
import socket
import subprocess
import sys
from pathlib import Path
from typing import Optional

import segno


import ipaddress

def _is_real_lan_ipv4(ip: str) -> bool:
    try:
        addr = ipaddress.IPv4Address(ip)
    except ValueError:
        return False
    # Exclude loopback, link-local (169.254.x.x), and VPN/TUN benchmark range (198.18.0.0/15)
    if addr.is_loopback or addr.is_link_local:
        return False
    if addr in ipaddress.IPv4Network("198.18.0.0/15"):
        return False
    return addr.is_private


def _detect_windows_gateway_lan_ip() -> str | None:
    if sys.platform != "win32":
        return None
    try:
        raw = subprocess.check_output(
            ["ipconfig"], stderr=subprocess.DEVNULL, timeout=3
        )
        # Decode using system ANSI or UTF-8
        for enc in ("gbk", "utf-8", "mbcs"):
            try:
                text = raw.decode(enc)
                break
            except UnicodeDecodeError:
                continue
        else:
            text = raw.decode("utf-8", errors="ignore")
    except Exception:
        return None

    virtual_keywords = ("vmware", "virtualbox", "vethernet", "hyper-v", "wsl", "openvpn", "tap-", "tun", "clash", "mihomo", "ziyoumao")
    blocks = re.split(r"\r?\n(?=\S)", text)
    best_with_gw: list[str] = []
    fallback_physical: list[str] = []

    ipv4_re = re.compile(r"IPv4[^:\n]*:\s*(\d+\.\d+\.\d+\.\d+)", re.IGNORECASE)
    gw_re = re.compile(r"(?:Default Gateway|默认网关)[^:\n]*:\s*(\d+\.\d+\.\d+\.\d+)", re.IGNORECASE)

    for block in blocks:
        first_line = block.splitlines()[0].lower() if block.splitlines() else ""
        if any(k in first_line for k in virtual_keywords):
            continue
        ips = [ip for ip in ipv4_re.findall(block) if _is_real_lan_ipv4(ip)]
        if not ips:
            continue
        gws = gw_re.findall(block)
        if gws:
            best_with_gw.extend(ips)
        else:
            fallback_physical.extend(ips)

    if best_with_gw:
        return best_with_gw[0]
    if fallback_physical:
        return fallback_physical[0]
    return None


def get_lan_ip() -> str:
    """Detect the primary LAN IPv4 address for mobile access, ignoring VPN/VM interfaces."""
    win_ip = _detect_windows_gateway_lan_ip()
    if win_ip:
        return win_ip

    candidates: list[str] = []
    try:
        hostname = socket.gethostname()
        for info in socket.getaddrinfo(hostname, None, socket.AF_INET):
            ip = info[4][0]
            if ip and ip not in candidates:
                candidates.append(ip)
    except Exception:
        pass

    for ip in candidates:
        if _is_real_lan_ipv4(ip) and ip.startswith("192.168.") and not ip.endswith(".1"):
            return ip
    for ip in candidates:
        if _is_real_lan_ipv4(ip) and not ip.endswith(".1"):
            return ip
    for ip in candidates:
        if _is_real_lan_ipv4(ip):
            return ip

    return "127.0.0.1"


def make_qr_svg_data_uri(content: str, scale: int = 5, border: int = 2) -> str:
    qr = segno.make(content, error="m")
    buf = io.BytesIO()
    qr.save(buf, kind="svg", scale=scale, border=border, xmldecl=False, svgclass="qr-svg")
    encoded = base64.b64encode(buf.getvalue()).decode("ascii")
    return f"data:image/svg+xml;base64,{encoded}"


_ILLEGAL_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def sanitize_filename(name: str, max_len: int = 110) -> str:
    cleaned = _ILLEGAL_CHARS.sub("_", name or "bilibili_video")
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" .")
    if not cleaned:
        cleaned = "bilibili_video"
    if len(cleaned) > max_len:
        cleaned = cleaned[:max_len].rstrip(" .")
    return cleaned


def open_in_explorer(target: Path, select_file: bool = False) -> bool:
    if sys.platform != "win32":
        return False
    target = Path(target)
    if select_file and target.is_file():
        subprocess.Popen(["explorer", "/select,", str(target)])
        return True
    folder = target if target.is_dir() else target.parent
    if folder.exists():
        os.startfile(str(folder))
        return True
    return False


def format_duration(seconds: Optional[float]) -> str:
    if seconds is None or seconds < 0:
        return "--:--"
    total = int(round(seconds))
    h, rem = divmod(total, 3600)
    m, s = divmod(rem, 60)
    if h > 0:
        return f"{h}:{m:02d}:{s:02d}"
    return f"{m:02d}:{s:02d}"

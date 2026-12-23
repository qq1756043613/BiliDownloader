from __future__ import annotations

import os
import threading
import time
import webbrowser

import uvicorn

from app.utils import get_lan_ip

PORT = int(os.environ.get("BILI_PORT", "8765"))


def _open_browser_later(url: str) -> None:
    time.sleep(1.5)
    try:
        webbrowser.open(url)
    except Exception:
        pass


def main() -> None:
    local_url = f"http://127.0.0.1:{PORT}"
    lan_ip = get_lan_ip()
    lan_url = f"http://{lan_ip}:{PORT}"

    print("=" * 56)
    print("  BiliDownloader 哔哩哔哩视频 & 音频本地下载器")
    print("=" * 56)
    print(f"  本机访问：{local_url}")
    print(f"  局域网访问（手机同 Wi-Fi）：{lan_url}")
    print("  按 Ctrl+C 或直接关闭窗口即可停止服务")
    print("=" * 56)

    if os.environ.get("BILI_NO_BROWSER") != "1":
        threading.Thread(target=_open_browser_later, args=(local_url,), daemon=True).start()

    uvicorn.run("app.main:app", host="0.0.0.0", port=PORT, log_level="warning")


if __name__ == "__main__":
    main()

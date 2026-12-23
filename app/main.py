from __future__ import annotations

import asyncio
import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlparse

import httpx
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import auth, parser
from .config import STATIC_DIR, AppConfig, load_config, save_config
from .downloader import download_manager
from .utils import get_lan_ip, make_qr_svg_data_uri, open_in_explorer

SERVER_PORT = int(os.environ.get("BILI_PORT", "8765"))


@asynccontextmanager
async def lifespan(_app: FastAPI):
    download_manager.attach_loop(asyncio.get_running_loop())
    yield


app = FastAPI(title="BiliDownloader", lifespan=lifespan)


class ParseRequest(BaseModel):
    input: str = Field(..., min_length=1)


class DownloadItemRequest(BaseModel):
    url: str
    bvid: str = ""
    title: str
    part_title: str = ""
    page: int = 1
    is_multi_part: bool = False
    cover: str = ""
    uploader: str = ""
    mode: str = Field(default="video", pattern="^(video|audio)$")
    quality_label: str = ""
    format_selector: str = "best"
    audio_format: str = Field(default="mp3", pattern="^(mp3|m4a)$")
    audio_quality: str = "192"


class EnqueueRequest(BaseModel):
    items: list[DownloadItemRequest] = Field(..., min_length=1)


class CookieImportRequest(BaseModel):
    cookie: str = Field(..., min_length=1)


class UseLoginToggleRequest(BaseModel):
    enabled: bool


class SettingsUpdateRequest(BaseModel):
    download_dir: str = Field(..., min_length=1)
    max_concurrent: int = Field(default=2, ge=1, le=5)


@app.get("/api/health")
async def health() -> dict[str, Any]:
    return {"status": "ok"}


@app.post("/api/shutdown")
async def shutdown_server(request: Request) -> dict[str, Any]:
    client_host = (request.client.host if request.client else "") or ""
    if client_host not in ("127.0.0.1", "::1", "localhost"):
        raise HTTPException(status_code=403, detail="仅允许本机关闭服务")

    async def _exit_soon() -> None:
        await asyncio.sleep(0.3)
        os._exit(0)

    asyncio.create_task(_exit_soon())
    return {"shutting_down": True}


@app.get("/api/network-info")
async def network_info(request: Request) -> dict[str, Any]:
    lan_ip = get_lan_ip()
    port = request.url.port or SERVER_PORT
    lan_url = f"http://{lan_ip}:{port}"
    local_url = f"http://127.0.0.1:{port}"
    return {
        "lan_ip": lan_ip,
        "port": port,
        "lan_url": lan_url,
        "local_url": local_url,
        "qr_svg": make_qr_svg_data_uri(lan_url, scale=5, border=2),
    }


@app.get("/api/image-proxy")
async def image_proxy(url: str = Query(...)) -> Response:
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if parsed.scheme not in ("http", "https") or not (
        host.endswith("hdslb.com") or host.endswith("bilibili.com")
    ):
        raise HTTPException(status_code=400, detail="不支持的图片来源")
    try:
        async with httpx.AsyncClient(headers=auth.BILI_HEADERS, timeout=10.0) as client:
            resp = await client.get(url)
            if resp.status_code != 200:
                raise HTTPException(status_code=404, detail="图片加载失败")
            ct = resp.headers.get("content-type", "image/jpeg")
            return Response(
                content=resp.content,
                media_type=ct,
                headers={"Cache-Control": "public, max-age=86400"},
            )
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc))


# ---- Auth (Optional Login) ----

@app.get("/api/auth/status")
async def auth_status(refresh: bool = False) -> dict[str, Any]:
    return await auth.get_auth_status(force_refresh=refresh)


@app.post("/api/auth/qr/generate")
async def auth_qr_generate() -> dict[str, Any]:
    try:
        return await auth.generate_qr()
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@app.get("/api/auth/qr/poll")
async def auth_qr_poll(qrcode_key: str = Query(..., min_length=4)) -> dict[str, Any]:
    try:
        return await auth.poll_qr(qrcode_key)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@app.post("/api/auth/cookie")
async def auth_import_cookie(body: CookieImportRequest) -> dict[str, Any]:
    try:
        return await auth.import_cookie_string(body.cookie)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@app.post("/api/auth/mode")
async def auth_toggle_mode(body: UseLoginToggleRequest) -> dict[str, Any]:
    auth.set_use_login(body.enabled)
    return await auth.get_auth_status()


@app.post("/api/auth/logout")
async def auth_logout() -> dict[str, Any]:
    auth.logout()
    return await auth.get_auth_status()


# ---- Video Parse ----

@app.post("/api/parse")
async def parse_video_endpoint(body: ParseRequest) -> dict[str, Any]:
    try:
        return await parser.parse_video(body.input)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        msg = str(exc) or "视频解析失败"
        if "412" in msg:
            msg = "触发了 B 站频率限制 (412)，请稍后重试或扫码登录后再试"
        raise HTTPException(status_code=500, detail=msg)


# ---- Tasks & Queue ----

@app.get("/api/tasks")
async def list_tasks() -> dict[str, Any]:
    return {"tasks": download_manager.list_tasks()}


@app.post("/api/tasks")
async def enqueue_tasks(body: EnqueueRequest) -> dict[str, Any]:
    created = download_manager.enqueue_tasks([i.model_dump() for i in body.items])
    return {"tasks": created}


@app.post("/api/tasks/{task_id}/cancel")
async def cancel_task(task_id: str) -> dict[str, Any]:
    task = download_manager.cancel_task(task_id)
    if not task:
        raise HTTPException(status_code=404, detail="任务不存在")
    return {"task": task}


@app.post("/api/tasks/{task_id}/retry")
async def retry_task(task_id: str) -> dict[str, Any]:
    task = download_manager.retry_task(task_id)
    if not task:
        raise HTTPException(status_code=404, detail="任务不存在")
    return {"task": task}


@app.delete("/api/tasks/{task_id}")
async def delete_task(task_id: str, delete_file: bool = False) -> dict[str, Any]:
    ok = download_manager.delete_task(task_id, delete_file=delete_file)
    if not ok:
        raise HTTPException(status_code=404, detail="任务不存在")
    return {"deleted": True}


@app.post("/api/tasks/clear-finished")
async def clear_finished_tasks() -> dict[str, Any]:
    count = download_manager.clear_finished()
    return {"cleared": count}


@app.get("/api/tasks/{task_id}/file")
async def download_task_file(task_id: str) -> FileResponse:
    task = download_manager.get_task(task_id)
    if not task or not task.get("file_path"):
        raise HTTPException(status_code=404, detail="文件不存在")
    path = Path(task["file_path"])
    if not path.is_file():
        raise HTTPException(status_code=404, detail="本地文件已被移动或删除")
    encoded_name = quote(path.name)
    return FileResponse(
        path=path,
        media_type="application/octet-stream",
        headers={
            "Content-Disposition": f"attachment; filename=\"download{path.suffix}\"; filename*=UTF-8''{encoded_name}"
        },
    )


@app.post("/api/tasks/{task_id}/open-folder")
async def open_task_folder(task_id: str) -> dict[str, Any]:
    task = download_manager.get_task(task_id)
    if not task or not task.get("file_path"):
        raise HTTPException(status_code=404, detail="文件路径不存在")
    path = Path(task["file_path"])
    ok = open_in_explorer(path, select_file=path.is_file())
    if not ok:
        raise HTTPException(status_code=400, detail="无法打开本地文件夹")
    return {"opened": True}


# ---- Live Progress SSE ----

@app.get("/api/events")
async def sse_events(request: Request) -> StreamingResponse:
    queue = download_manager.subscribe()

    async def event_stream():
        try:
            yield "event: connected\ndata: {}\n\n"
            while True:
                if await request.is_disconnected():
                    break
                try:
                    msg = await asyncio.wait_for(queue.get(), timeout=20.0)
                    yield f"data: {msg}\n\n"
                except asyncio.TimeoutError:
                    yield ": heartbeat\n\n"
        finally:
            download_manager.unsubscribe(queue)

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


# ---- Settings ----

@app.get("/api/settings")
async def get_settings() -> dict[str, Any]:
    return load_config().model_dump()


@app.put("/api/settings")
async def update_settings(body: SettingsUpdateRequest) -> dict[str, Any]:
    cur = load_config()
    updated = AppConfig(
        download_dir=body.download_dir,
        max_concurrent=body.max_concurrent,
        use_login_when_available=cur.use_login_when_available,
    )
    try:
        saved = save_config(updated)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"保存路径无效：{exc}")
    download_manager.trigger_schedule()
    return saved.model_dump()


@app.post("/api/settings/open-download-dir")
async def open_download_dir() -> dict[str, Any]:
    cfg = load_config()
    path = Path(cfg.download_dir)
    path.mkdir(parents=True, exist_ok=True)
    ok = open_in_explorer(path, select_file=False)
    if not ok:
        raise HTTPException(status_code=400, detail="无法打开下载目录")
    return {"opened": True}


# ---- Static Frontend ----

app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/")
async def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")

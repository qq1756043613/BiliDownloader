from __future__ import annotations

import asyncio
import json
import os
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import imageio_ffmpeg
import yt_dlp

from .auth import BILI_HEADERS, get_active_cookie_file
from .config import HISTORY_FILE, load_config
from .utils import sanitize_filename


class DownloadCancelled(Exception):
    """Raised inside yt-dlp progress hook when a task is cancelled."""


def _format_speed(speed_bps: float | None) -> str:
    if not speed_bps or speed_bps <= 0:
        return ""
    if speed_bps >= 1024 * 1024:
        return f"{speed_bps / (1024 * 1024):.2f} MB/s"
    if speed_bps >= 1024:
        return f"{speed_bps / 1024:.1f} KB/s"
    return f"{int(speed_bps)} B/s"


def _format_eta(eta_seconds: float | None) -> str:
    if eta_seconds is None or eta_seconds < 0:
        return ""
    total = int(round(eta_seconds))
    m, s = divmod(total, 60)
    h, m = divmod(m, 60)
    if h > 0:
        return f"{h:02d}:{m:02d}:{s:02d}"
    return f"{m:02d}:{s:02d}"


def _unique_stem(directory: Path, stem: str, ext: str) -> str:
    candidate = stem
    idx = 2
    while (directory / f"{candidate}.{ext}").exists():
        candidate = f"{stem} ({idx})"
        idx += 1
    return candidate


class DownloadManager:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._tasks: dict[str, dict[str, Any]] = {}
        self._cancel_events: dict[str, threading.Event] = {}
        self._queue: list[str] = []
        self._active_ids: set[str] = set()
        self._executor = ThreadPoolExecutor(max_workers=5, thread_name_prefix="bili-dl")
        self._subscribers: set[asyncio.Queue[str]] = set()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._last_broadcast: dict[str, float] = {}
        self._ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()
        self._load_history()

    def attach_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    def _load_history(self) -> None:
        if not HISTORY_FILE.exists():
            return
        try:
            items = json.loads(HISTORY_FILE.read_text(encoding="utf-8"))
            if not isinstance(items, list):
                return
            for item in items:
                tid = item.get("id")
                if not tid:
                    continue
                if item.get("status") in ("queued", "downloading", "merging"):
                    item["status"] = "failed"
                    item["error"] = "上次程序关闭时任务未完成，可点击重试"
                    item["speed"] = ""
                    item["eta"] = ""
                self._tasks[tid] = item
        except Exception:
            pass

    def _save_history_locked(self) -> None:
        items = sorted(
            self._tasks.values(), key=lambda t: t.get("created_at", 0), reverse=True
        )[:200]
        try:
            tmp = HISTORY_FILE.with_suffix(".json.tmp")
            tmp.write_text(
                json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            tmp.replace(HISTORY_FILE)
        except Exception:
            pass

    def subscribe(self) -> asyncio.Queue[str]:
        q: asyncio.Queue[str] = asyncio.Queue(maxsize=100)
        self._subscribers.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue[str]) -> None:
        self._subscribers.discard(q)

    def _broadcast_event(self, event_type: str, payload: dict[str, Any]) -> None:
        if not self._loop or not self._subscribers:
            return
        msg = json.dumps({"type": event_type, "data": payload}, ensure_ascii=False)

        def _push() -> None:
            dead: list[asyncio.Queue[str]] = []
            for q in list(self._subscribers):
                try:
                    if q.full():
                        try:
                            q.get_nowait()
                        except asyncio.QueueEmpty:
                            pass
                    q.put_nowait(msg)
                except Exception:
                    dead.append(q)
            for q in dead:
                self._subscribers.discard(q)

        try:
            self._loop.call_soon_threadsafe(_push)
        except RuntimeError:
            pass

    def _emit_task(self, task_snapshot: dict[str, Any], force: bool = False) -> None:
        tid = task_snapshot["id"]
        now = time.monotonic()
        if not force and (now - self._last_broadcast.get(tid, 0.0)) < 0.25:
            return
        self._last_broadcast[tid] = now
        self._broadcast_event("task_update", task_snapshot)

    def list_tasks(self) -> list[dict[str, Any]]:
        with self._lock:
            items = []
            for t in self._tasks.values():
                copy = dict(t)
                fp = copy.get("file_path")
                copy["file_exists"] = bool(fp and Path(fp).is_file())
                items.append(copy)
            items.sort(key=lambda x: x.get("created_at", 0), reverse=True)
            return items

    def get_task(self, task_id: str) -> dict[str, Any] | None:
        with self._lock:
            t = self._tasks.get(task_id)
            if not t:
                return None
            copy = dict(t)
            fp = copy.get("file_path")
            copy["file_exists"] = bool(fp and Path(fp).is_file())
            return copy

    def enqueue_tasks(self, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        created: list[dict[str, Any]] = []
        now = time.time()
        with self._lock:
            for idx, item in enumerate(items):
                tid = uuid.uuid4().hex[:12]
                task = {
                    "id": tid,
                    "url": item["url"],
                    "bvid": item.get("bvid") or "",
                    "title": item.get("title") or "B站视频",
                    "part_title": item.get("part_title") or "",
                    "page": int(item.get("page") or 1),
                    "is_multi_part": bool(item.get("is_multi_part", False)),
                    "cover": item.get("cover") or "",
                    "uploader": item.get("uploader") or "",
                    "mode": item.get("mode", "video"),
                    "quality_label": item.get("quality_label") or "",
                    "format_selector": item.get("format_selector") or "best",
                    "audio_format": item.get("audio_format") or "mp3",
                    "audio_quality": str(item.get("audio_quality") or "192"),
                    "status": "queued",
                    "progress": 0.0,
                    "speed": "",
                    "eta": "",
                    "downloaded_bytes": 0,
                    "total_bytes": 0,
                    "file_path": None,
                    "file_name": None,
                    "file_size": None,
                    "error": None,
                    "created_at": now + idx * 0.001,
                    "updated_at": now,
                }
                self._tasks[tid] = task
                self._cancel_events[tid] = threading.Event()
                self._queue.append(tid)
                created.append(dict(task))
            self._save_history_locked()
            self._schedule_locked()

        for snap in created:
            self._emit_task(snap, force=True)
        return created

    def _schedule_locked(self) -> None:
        max_concurrent = load_config().max_concurrent
        while len(self._active_ids) < max_concurrent and self._queue:
            tid = self._queue.pop(0)
            task = self._tasks.get(tid)
            if not task or task.get("status") != "queued":
                continue
            self._active_ids.add(tid)
            task["status"] = "downloading"
            task["updated_at"] = time.time()
            self._cancel_events[tid] = threading.Event()
            snap = dict(task)
            self._executor.submit(self._run_download, tid)
            self._emit_task(snap, force=True)

    def trigger_schedule(self) -> None:
        with self._lock:
            self._schedule_locked()

    def cancel_task(self, task_id: str) -> dict[str, Any] | None:
        with self._lock:
            task = self._tasks.get(task_id)
            if not task:
                return None
            if task["status"] == "queued":
                if task_id in self._queue:
                    self._queue.remove(task_id)
                task["status"] = "cancelled"
                task["error"] = "已取消"
                task["speed"] = ""
                task["eta"] = ""
                task["updated_at"] = time.time()
                self._save_history_locked()
                snap = dict(task)
                self._emit_task(snap, force=True)
                return snap
            if task["status"] in ("downloading", "merging"):
                ev = self._cancel_events.get(task_id)
                if ev:
                    ev.set()
                task["error"] = "正在取消..."
                snap = dict(task)
                self._emit_task(snap, force=True)
                return snap
            return dict(task)

    def retry_task(self, task_id: str) -> dict[str, Any] | None:
        with self._lock:
            task = self._tasks.get(task_id)
            if not task:
                return None
            if task["status"] in ("queued", "downloading", "merging"):
                return dict(task)
            task["status"] = "queued"
            task["progress"] = 0.0
            task["speed"] = ""
            task["eta"] = ""
            task["downloaded_bytes"] = 0
            task["total_bytes"] = 0
            task["error"] = None
            task["file_path"] = None
            task["file_name"] = None
            task["file_size"] = None
            task["updated_at"] = time.time()
            self._cancel_events[task_id] = threading.Event()
            self._queue.append(task_id)
            self._save_history_locked()
            snap = dict(task)
            self._schedule_locked()
        self._emit_task(snap, force=True)
        return snap

    def delete_task(self, task_id: str, delete_file: bool = False) -> bool:
        file_to_remove: Path | None = None
        with self._lock:
            task = self._tasks.get(task_id)
            if not task:
                return False
            if task["status"] in ("downloading", "merging"):
                ev = self._cancel_events.get(task_id)
                if ev:
                    ev.set()
            if task_id in self._queue:
                self._queue.remove(task_id)
            if delete_file and task.get("file_path"):
                file_to_remove = Path(task["file_path"])
            self._tasks.pop(task_id, None)
            self._save_history_locked()

        if file_to_remove and file_to_remove.is_file():
            try:
                file_to_remove.unlink()
            except Exception:
                pass
        self._broadcast_event("task_deleted", {"id": task_id})
        return True

    def clear_finished(self) -> int:
        removed_ids: list[str] = []
        with self._lock:
            for tid, t in list(self._tasks.items()):
                if t["status"] in ("completed", "failed", "cancelled"):
                    self._tasks.pop(tid, None)
                    removed_ids.append(tid)
            if removed_ids:
                self._save_history_locked()
        if removed_ids:
            self._broadcast_event("tasks_cleared", {"ids": removed_ids})
        return len(removed_ids)

    def _run_download(self, task_id: str) -> None:
        with self._lock:
            task = self._tasks.get(task_id)
            if not task:
                self._active_ids.discard(task_id)
                return
            snapshot = dict(task)
            cancel_event = self._cancel_events.get(task_id) or threading.Event()

        cfg = load_config()
        download_dir = Path(cfg.download_dir)
        download_dir.mkdir(parents=True, exist_ok=True)

        mode = snapshot["mode"]
        audio_format = (snapshot.get("audio_format") or "mp3").lower()
        if audio_format not in ("mp3", "m4a"):
            audio_format = "mp3"
        target_ext = "mp4" if mode == "video" else audio_format

        raw_name = snapshot["title"]
        if snapshot.get("is_multi_part") and snapshot.get("part_title"):
            raw_name = f"{raw_name} - P{snapshot['page']} {snapshot['part_title']}"
        base_stem = sanitize_filename(raw_name)
        unique_stem = _unique_stem(download_dir, base_stem, target_ext)
        outtmpl = str(download_dir / f"{unique_stem}.%(ext)s")

        final_files: list[str] = []
        temp_prefix = str(download_dir / unique_stem)

        def progress_hook(d: dict[str, Any]) -> None:
            if cancel_event.is_set():
                raise DownloadCancelled()
            status = d.get("status")
            if status == "downloading":
                downloaded = int(d.get("downloaded_bytes") or 0)
                total = int(d.get("total_bytes") or d.get("total_bytes_estimate") or 0)
                pct = (downloaded / total * 100.0) if total > 0 else 0.0
                pct = min(99.5, max(0.0, pct))
                speed_str = _format_speed(d.get("speed"))
                eta_str = _format_eta(d.get("eta"))
                with self._lock:
                    t = self._tasks.get(task_id)
                    if not t:
                        return
                    t["status"] = "downloading"
                    t["progress"] = round(pct, 1)
                    t["speed"] = speed_str
                    t["eta"] = eta_str
                    t["downloaded_bytes"] = downloaded
                    t["total_bytes"] = total
                    t["updated_at"] = time.time()
                    snap = dict(t)
                self._emit_task(snap, force=False)
            elif status == "finished":
                fn = d.get("filename")
                if fn:
                    final_files.append(fn)
                with self._lock:
                    t = self._tasks.get(task_id)
                    if not t:
                        return
                    t["status"] = "merging"
                    t["progress"] = 99.0
                    t["speed"] = ""
                    t["eta"] = ""
                    t["updated_at"] = time.time()
                    snap = dict(t)
                self._emit_task(snap, force=True)

        def postprocessor_hook(d: dict[str, Any]) -> None:
            if cancel_event.is_set():
                raise DownloadCancelled()
            if d.get("status") == "finished":
                fp = (d.get("info_dict") or {}).get("filepath")
                if fp:
                    final_files.append(fp)

        ydl_opts: dict[str, Any] = {
            "quiet": True,
            "no_warnings": True,
            "noprogress": True,
            "noplaylist": True,
            "outtmpl": outtmpl,
            "ffmpeg_location": self._ffmpeg_exe,
            "http_headers": BILI_HEADERS,
            "progress_hooks": [progress_hook],
            "postprocessor_hooks": [postprocessor_hook],
            "retries": 5,
            "fragment_retries": 5,
            "concurrent_fragment_downloads": 3,
            "overwrites": True,
        }

        cookie_file = get_active_cookie_file()
        if cookie_file:
            ydl_opts["cookiefile"] = cookie_file

        if mode == "video":
            ydl_opts["format"] = snapshot["format_selector"]
            ydl_opts["merge_output_format"] = "mp4"
        else:
            ydl_opts["format"] = snapshot["format_selector"]
            ydl_opts["postprocessors"] = [
                {
                    "key": "FFmpegExtractAudio",
                    "preferredcodec": audio_format,
                    "preferredquality": snapshot.get("audio_quality") or "192",
                }
            ]

        try:
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                info = ydl.extract_info(snapshot["url"], download=True)
                # Resolve actual output file path
                output_path: Path | None = None
                expected = download_dir / f"{unique_stem}.{target_ext}"
                if expected.is_file():
                    output_path = expected
                else:
                    req_dls = (info or {}).get("requested_downloads") or []
                    for rd in req_dls:
                        fp = rd.get("filepath")
                        if fp and Path(fp).is_file():
                            output_path = Path(fp)
                            break
                    if not output_path:
                        for fp in reversed(final_files):
                            if Path(fp).is_file():
                                output_path = Path(fp)
                                break

            if not output_path or not output_path.is_file():
                raise RuntimeError("下载似乎已完成，但未找到最终输出文件")

            file_size = output_path.stat().st_size
            with self._lock:
                t = self._tasks.get(task_id)
                if t:
                    t["status"] = "completed"
                    t["progress"] = 100.0
                    t["speed"] = ""
                    t["eta"] = ""
                    t["file_path"] = str(output_path)
                    t["file_name"] = output_path.name
                    t["file_size"] = file_size
                    t["total_bytes"] = file_size
                    t["downloaded_bytes"] = file_size
                    t["error"] = None
                    t["updated_at"] = time.time()
                    self._save_history_locked()
                    snap = dict(t)
                    snap["file_exists"] = True
                else:
                    snap = None
            if snap:
                self._emit_task(snap, force=True)

        except DownloadCancelled:
            self._cleanup_partials(download_dir, unique_stem)
            with self._lock:
                t = self._tasks.get(task_id)
                if t:
                    t["status"] = "cancelled"
                    t["error"] = "已取消"
                    t["speed"] = ""
                    t["eta"] = ""
                    t["updated_at"] = time.time()
                    self._save_history_locked()
                    snap = dict(t)
                else:
                    snap = None
            if snap:
                self._emit_task(snap, force=True)

        except Exception as exc:
            self._cleanup_partials(download_dir, unique_stem)
            err_msg = str(exc) or "下载失败"
            if "HTTP Error 412" in err_msg:
                err_msg = "触发了 B 站频率限制 (412)，请稍后重试或扫码登录后再试"
            elif "Requested format is not available" in err_msg:
                err_msg = "所选清晰度不可用，请重新解析链接并选择其他清晰度"
            with self._lock:
                t = self._tasks.get(task_id)
                if t:
                    t["status"] = "failed"
                    t["error"] = err_msg[:300]
                    t["speed"] = ""
                    t["eta"] = ""
                    t["updated_at"] = time.time()
                    self._save_history_locked()
                    snap = dict(t)
                else:
                    snap = None
            if snap:
                self._emit_task(snap, force=True)

        finally:
            with self._lock:
                self._active_ids.discard(task_id)
                self._cancel_events.pop(task_id, None)
                self._schedule_locked()

    @staticmethod
    def _cleanup_partials(directory: Path, stem: str) -> None:
        try:
            for p in directory.iterdir():
                if p.name.startswith(stem) and (
                    p.name.endswith(".part")
                    or p.name.endswith(".ytdl")
                    or ".f" in p.name
                ):
                    try:
                        p.unlink()
                    except Exception:
                        pass
        except Exception:
            pass


download_manager = DownloadManager()

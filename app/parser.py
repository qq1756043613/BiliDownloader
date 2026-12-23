from __future__ import annotations

import asyncio
import re
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx
import yt_dlp

from .auth import BILI_HEADERS, get_active_cookie_file, read_cookies_dict
from .utils import format_duration

_URL_RE = re.compile(r"https?://[^\s<>\"'）】》\]]+")
_BVID_RE = re.compile(r"(BV[0-9A-Za-z]{10})")
_AVID_RE = re.compile(r"(?:^|[^0-9A-Za-z])av(\d+)", re.IGNORECASE)


def extract_candidate_input(raw_text: str) -> str:
    text = (raw_text or "").strip()
    if not text:
        raise ValueError("请先粘贴哔哩哔哩视频链接或分享文案")

    m = _URL_RE.search(text)
    if m:
        url = m.group(0).rstrip(".,;!?，。；！？、")
        return url

    bv = _BVID_RE.search(text)
    if bv:
        return f"https://www.bilibili.com/video/{bv.group(1)}"

    av = _AVID_RE.search(text)
    if av:
        return f"https://www.bilibili.com/video/av{av.group(1)}"

    raise ValueError("未能识别有效的哔哩哔哩视频链接或 BV/av 号，请检查输入")


async def resolve_url(raw_text: str) -> dict[str, Any]:
    candidate = extract_candidate_input(raw_text)
    parsed = urlparse(candidate)
    host = (parsed.netloc or "").lower()

    # Follow redirects for short links (b23.tv / bili2233.cn / b22.top)
    if any(short in host for short in ("b23.tv", "bili2233.cn", "b22.top")):
        async with httpx.AsyncClient(
            headers=BILI_HEADERS, follow_redirects=True, timeout=12.0
        ) as client:
            resp = await client.get(candidate)
            candidate = str(resp.url)
            parsed = urlparse(candidate)
            host = (parsed.netloc or "").lower()

    if "bilibili.com" not in host and "b23.tv" not in host:
        raise ValueError("目前仅支持哔哩哔哩（bilibili.com / b23.tv）视频链接")

    qs = parse_qs(parsed.query)
    page_num = 1
    if "p" in qs and qs["p"]:
        try:
            page_num = max(1, int(qs["p"][0]))
        except ValueError:
            page_num = 1

    bvid_match = _BVID_RE.search(candidate)
    aid_match = _AVID_RE.search(parsed.path)

    bvid = bvid_match.group(1) if bvid_match else None
    aid = int(aid_match.group(1)) if (not bvid and aid_match) else None

    if bvid:
        canonical = f"https://www.bilibili.com/video/{bvid}"
        if page_num > 1:
            canonical += f"?p={page_num}"
    elif aid:
        canonical = f"https://www.bilibili.com/video/av{aid}"
        if page_num > 1:
            canonical += f"?p={page_num}"
    else:
        canonical = candidate

    return {
        "canonical_url": canonical,
        "bvid": bvid,
        "aid": aid,
        "current_page": page_num,
    }


async def _fetch_bili_view_api(bvid: str | None, aid: int | None) -> dict[str, Any] | None:
    if not bvid and not aid:
        return None
    params = {"bvid": bvid} if bvid else {"aid": aid}
    cookies = read_cookies_dict() if get_active_cookie_file() else {}
    try:
        async with httpx.AsyncClient(
            headers=BILI_HEADERS, cookies=cookies, timeout=10.0
        ) as client:
            resp = await client.get(
                "https://api.bilibili.com/x/web-interface/view", params=params
            )
            payload = resp.json()
            if payload.get("code") == 0 and payload.get("data"):
                return payload["data"]
    except Exception:
        return None
    return None


def _quality_name(height: int, fps: float | None, vbr: float | None) -> str:
    fps_val = fps or 0
    is_high_fps = fps_val >= 50
    if height >= 2160:
        return "4K 超清" + (" 60帧" if is_high_fps else "")
    if height >= 1440:
        return "2K 超清" + (" 60帧" if is_high_fps else "")
    if height >= 1080:
        if is_high_fps:
            return "1080P 60帧"
        if vbr and vbr >= 3500:
            return "1080P 高码率"
        return "1080P 高清"
    if height >= 720:
        return "720P 60帧" if is_high_fps else "720P 高清"
    if height >= 480:
        return "480P 清晰"
    if height >= 360:
        return "360P 流畅"
    return f"{height}P"


def _codec_label(vcodec: str) -> str:
    vc = (vcodec or "").lower()
    if vc.startswith("avc") or "h264" in vc:
        return "H.264"
    if vc.startswith("hev") or vc.startswith("hvc") or "265" in vc:
        return "HEVC"
    if vc.startswith("av01") or "av1" in vc:
        return "AV1"
    return vc.upper() if vc and vc != "none" else ""


def _codec_priority(vcodec: str) -> int:
    """Prefer H.264 (avc) for widest playback compatibility, then HEVC, then AV1."""
    vc = (vcodec or "").lower()
    if vc.startswith("avc") or "h264" in vc:
        return 3
    if vc.startswith("hev") or vc.startswith("hvc"):
        return 2
    if vc.startswith("av01"):
        return 1
    return 0


def _estimate_size(fmt: dict[str, Any], duration: float | None) -> int | None:
    size = fmt.get("filesize") or fmt.get("filesize_approx")
    if size and size > 0:
        return int(size)
    tbr = fmt.get("tbr") or fmt.get("vbr") or fmt.get("abr")
    if tbr and duration and duration > 0:
        return int((tbr * 1000 / 8) * duration)
    return None


def _extract_ytdlp_info_sync(url: str, cookie_file: str | None) -> dict[str, Any]:
    ydl_opts: dict[str, Any] = {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "skip_download": True,
        "socket_timeout": 15,
        "http_headers": BILI_HEADERS,
    }
    if cookie_file:
        ydl_opts["cookiefile"] = cookie_file

    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        info = ydl.extract_info(url, download=False)
        if not info:
            raise RuntimeError("未能解析到该视频信息")
        return info


def _build_formats(info: dict[str, Any], duration: float | None) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    formats = info.get("formats") or []

    audio_streams = [
        f
        for f in formats
        if f.get("acodec") and f.get("acodec") != "none" and (not f.get("vcodec") or f.get("vcodec") == "none")
    ]
    audio_streams.sort(key=lambda f: (f.get("abr") or f.get("tbr") or 0), reverse=True)
    best_audio_size = _estimate_size(audio_streams[0], duration) if audio_streams else 0

    # Group video streams by (height, high_fps, high_bitrate_1080)
    buckets: dict[tuple[int, bool, bool], list[dict[str, Any]]] = {}
    for f in formats:
        vcodec = f.get("vcodec") or "none"
        height = f.get("height")
        if vcodec == "none" or not height:
            continue
        fps = float(f.get("fps") or 0)
        vbr = float(f.get("vbr") or f.get("tbr") or 0)
        is_high_fps = fps >= 50
        is_high_bitrate = (height == 1080 and not is_high_fps and vbr >= 3500)
        key = (int(height), is_high_fps, is_high_bitrate)
        buckets.setdefault(key, []).append(f)

    video_qualities: list[dict[str, Any]] = []
    for (height, is_high_fps, is_high_bitrate), candidates in buckets.items():
        # Pick best codec candidate in this quality bucket (prefer H.264, then highest tbr)
        candidates.sort(
            key=lambda f: (
                _codec_priority(f.get("vcodec") or ""),
                float(f.get("tbr") or f.get("vbr") or 0),
            ),
            reverse=True,
        )
        chosen = candidates[0]
        fmt_id = str(chosen.get("format_id") or "")
        vcodec = chosen.get("vcodec") or ""
        acodec = chosen.get("acodec") or "none"
        fps = float(chosen.get("fps") or 0)
        vbr = float(chosen.get("vbr") or chosen.get("tbr") or 0)
        est_video = _estimate_size(chosen, duration)
        if acodec == "none":
            est_total = (est_video + (best_audio_size or 0)) if est_video else None
            selector = (
                f"{fmt_id}+bestaudio[ext=m4a]/"
                f"{fmt_id}+bestaudio/"
                f"bestvideo[height<={height}][vcodec^=avc]+bestaudio/"
                f"bestvideo[height<={height}]+bestaudio/"
                f"best[height<={height}]/best"
            )
        else:
            est_total = est_video
            selector = f"{fmt_id}/best[height<={height}]/best"

        if is_high_fps:
            batch_selector = (
                f"bestvideo[height<={height}][fps>=50][vcodec^=avc]+bestaudio[ext=m4a]/"
                f"bestvideo[height<={height}][fps>=50]+bestaudio/"
                f"bestvideo[height<={height}][vcodec^=avc]+bestaudio[ext=m4a]/"
                f"bestvideo[height<={height}]+bestaudio/"
                f"best[height<={height}]/best"
            )
        else:
            batch_selector = (
                f"bestvideo[height<={height}][vcodec^=avc]+bestaudio[ext=m4a]/"
                f"bestvideo[height<={height}]+bestaudio/"
                f"best[height<={height}]/best"
            )

        video_qualities.append(
            {
                "id": f"v_{height}_{'60' if is_high_fps else '30'}_{'hq' if is_high_bitrate else 'std'}",
                "format_id": fmt_id,
                "label": _quality_name(height, fps, vbr),
                "height": height,
                "width": chosen.get("width") or 0,
                "fps": int(round(fps)) if fps else None,
                "codec": _codec_label(vcodec),
                "estimated_size": est_total,
                "format_selector": selector,
                "batch_selector": batch_selector,
            }
        )

    video_qualities.sort(
        key=lambda q: (q["height"], q["fps"] or 0, 1 if "高码率" in q["label"] else 0),
        reverse=True,
    )

    # Audio quality presets
    audio_qualities: list[dict[str, Any]] = []
    seen_abr: set[int] = set()
    for a in audio_streams:
        abr = int(round(float(a.get("abr") or a.get("tbr") or 0)))
        bucket = 320 if abr >= 240 else (192 if abr >= 150 else (128 if abr >= 96 else 64))
        if bucket in seen_abr:
            continue
        seen_abr.add(bucket)
        fid = str(a.get("format_id") or "")
        label_map = {
            320: "高音质 (~320kbps)",
            192: "标准高音质 (~192kbps)",
            128: "标准音质 (~128kbps)",
            64: "省流音质 (~64kbps)",
        }
        audio_qualities.append(
            {
                "id": f"a_{bucket}",
                "format_id": fid,
                "label": label_map.get(bucket, f"{abr}kbps"),
                "abr": abr or bucket,
                "estimated_size": _estimate_size(a, duration),
                "format_selector": f"{fid}/bestaudio/best",
                "batch_selector": f"bestaudio[abr<={bucket + 32}]/bestaudio/best",
                "preferred_quality": str(bucket),
            }
        )

    if not audio_qualities:
        audio_qualities.append(
            {
                "id": "a_best",
                "format_id": "bestaudio",
                "label": "最高可用音质",
                "abr": 192,
                "estimated_size": best_audio_size or None,
                "format_selector": "bestaudio/best",
                "batch_selector": "bestaudio/best",
                "preferred_quality": "192",
            }
        )

    return video_qualities, audio_qualities


async def parse_video(raw_text: str) -> dict[str, Any]:
    resolved = await resolve_url(raw_text)
    canonical_url = resolved["canonical_url"]
    bvid = resolved["bvid"]
    aid = resolved["aid"]
    current_page = resolved["current_page"]

    cookie_file = get_active_cookie_file()
    view_task = asyncio.create_task(_fetch_bili_view_api(bvid, aid))
    ytdlp_task = asyncio.to_thread(_extract_ytdlp_info_sync, canonical_url, cookie_file)

    view_data, info = await asyncio.gather(view_task, ytdlp_task)

    title = (view_data or {}).get("title") or info.get("title") or "未命名视频"
    cover = (view_data or {}).get("pic") or info.get("thumbnail") or ""
    if cover.startswith("http://"):
        cover = "https://" + cover[len("http://") :]
    uploader = ((view_data or {}).get("owner") or {}).get("name") or info.get("uploader") or "UP主"
    bvid = (view_data or {}).get("bvid") or bvid or info.get("id") or ""

    pages: list[dict[str, Any]] = []
    if view_data and view_data.get("pages"):
        for p in view_data["pages"]:
            p_num = int(p.get("page") or 1)
            p_dur = p.get("duration")
            pages.append(
                {
                    "page": p_num,
                    "cid": p.get("cid"),
                    "title": p.get("part") or f"P{p_num}",
                    "duration": p_dur,
                    "duration_text": format_duration(p_dur),
                    "url": f"https://www.bilibili.com/video/{bvid}?p={p_num}" if bvid else canonical_url,
                }
            )
    else:
        p_dur = info.get("duration")
        pages.append(
            {
                "page": 1,
                "cid": None,
                "title": title,
                "duration": p_dur,
                "duration_text": format_duration(p_dur),
                "url": canonical_url,
            }
        )

    if current_page > len(pages):
        current_page = 1

    current_duration = next(
        (p["duration"] for p in pages if p["page"] == current_page),
        info.get("duration"),
    )
    video_qualities, audio_qualities = _build_formats(info, current_duration)

    return {
        "bvid": bvid,
        "url": canonical_url,
        "title": title,
        "cover": cover,
        "uploader": uploader,
        "duration": current_duration,
        "duration_text": format_duration(current_duration),
        "current_page": current_page,
        "is_multi_part": len(pages) > 1,
        "pages": pages,
        "video_qualities": video_qualities,
        "audio_qualities": audio_qualities,
        "using_login": bool(cookie_file),
    }

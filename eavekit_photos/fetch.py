"""下载大文件：断点续传、断了自动重连、核对大小和 sha256，完整了才改成正式文件名。

为什么：从 GitHub 下人脸模型（288 MB）这类大包，国内经常下到一半被对方断开。
原来的写法一断就整包重来，还可能把半截文件当成完整的用。这里把已下的部分留在 dest.part，
下次请求带 Range 接着下；任务失败后自动重试时也能接上，不用从头开始。
"""

import hashlib
import logging
import os
import re
import threading
import time
from pathlib import Path

import httpx

log = logging.getLogger("eavekit.photos")
CHUNK = 1024 * 1024
_locks: dict[str, threading.Lock] = {}
_guard = threading.Lock()


class DownloadError(RuntimeError):
    pass


def _lock(dest: Path) -> threading.Lock:
    with _guard:
        return _locks.setdefault(str(dest), threading.Lock())


def _total(r: httpx.Response) -> int | None:
    """响应里能看出的整个文件大小：206 看 Content-Range 的 /总长，200 看 Content-Length。"""
    cr = r.headers.get("content-range", "")
    m = re.fullmatch(r"bytes (?:\d+-\d+|\*)/(\d+|\*)", cr.strip())
    if m:
        return int(m.group(1)) if m.group(1) != "*" else None
    cl = r.headers.get("content-length")
    return int(cl) if r.status_code == 200 and cl and cl.isdigit() else None


def _start(r: httpx.Response) -> int:
    m = re.match(r"bytes (\d+)-", r.headers.get("content-range", "").strip())
    return int(m.group(1)) if m else -1


def _sha(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for b in iter(lambda: f.read(CHUNK), b""):
            h.update(b)
    return h.hexdigest()


def download(url: str, dest: Path, *, size: int | None = None, sha256: str = "", attempts: int = 8,
             client: httpx.Client | None = None, timeout: float = 60, backoff: float = 2.0) -> Path:
    """把 url 下载到 dest。size、sha256 已知就一并核对，不符删掉重来。返回 dest。

    一次调用内最多连 attempts 次，每次从 dest.part 已有的字节处续传；对方不支持 Range 时从头下。
    全部用完还没下完就抛 DownloadError，.part 留着给下一次调用接着下。
    """
    dest = Path(dest)
    part = dest.with_name(dest.name + ".part")
    sha256 = (sha256 or "").lower()
    with _lock(dest):
        dest.parent.mkdir(parents=True, exist_ok=True)
        http = client or httpx.Client(follow_redirects=True, timeout=httpx.Timeout(timeout, connect=30))
        try:
            total = _fetch(http, url, part, size, attempts, backoff)
        finally:
            if client is None:
                http.close()
        got = part.stat().st_size
        if total is not None and got != total:
            raise DownloadError(f"incomplete download {url}: {got}/{total} bytes, will resume next time")
        if sha256 and _sha(part) != sha256:
            part.unlink(missing_ok=True)
            raise DownloadError(f"sha256 mismatch for {url}, removed partial file")
        os.replace(part, dest)
        return dest


def _fetch(http: httpx.Client, url: str, part: Path, size: int | None, attempts: int, backoff: float) -> int | None:
    total = size
    last: Exception | None = None
    for i in range(max(1, attempts)):
        have = part.stat().st_size if part.exists() else 0
        if total is not None and have > total:
            part.unlink()
            have = 0
        if total is not None and have == total:
            return total
        # 要原样字节才能按偏移续传，所以不要压缩；iter_raw 不攒满一块再给，断开前收到的都能写进 .part
        headers = {"Accept-Encoding": "identity", **({"Range": f"bytes={have}-"} if have else {})}
        try:
            with http.stream("GET", url, headers=headers) as r:
                if r.status_code == 416 and have:
                    # 服务器说这个起点超出范围：要么已经下完，要么本地文件比远端还长，从头来
                    t = _total(r)
                    if t is not None and t == have:
                        return t
                    part.unlink(missing_ok=True)
                    continue
                if r.status_code >= 400:
                    if r.status_code in (408, 425, 429) or r.status_code >= 500:
                        raise httpx.HTTPStatusError(f"HTTP {r.status_code}", request=r.request, response=r)
                    r.raise_for_status()
                if r.status_code == 206 and _start(r) == have:
                    mode = "ab"
                else:
                    mode, have = "wb", 0
                t = _total(r)
                if t is not None:
                    if size is not None and t != size:
                        raise DownloadError(f"remote size {t} differs from expected {size} for {url}")
                    total = t
                if i or have:
                    log.info("download resume %s at %d/%s bytes (try %d)", url, have, total or "?", i + 1)
                else:
                    log.info("download %s (%s bytes)", url, total or "?")
                with part.open(mode) as f:
                    for chunk in r.iter_raw():
                        f.write(chunk)
            if total is None or part.stat().st_size >= total:
                return total
        except DownloadError:
            raise
        except httpx.HTTPStatusError as e:
            if e.response.status_code < 500 and e.response.status_code not in (408, 425, 429):
                raise
            last = e
        except (httpx.TransportError, OSError) as e:
            last = e
        got = part.stat().st_size if part.exists() else 0
        log.warning("download interrupted %s at %d/%s bytes: %s: %s", url, got, total or "?",
                    type(last).__name__ if last else "short", last or "connection closed early")
        if i + 1 < attempts:
            time.sleep(min(backoff * (2 ** i), 60))
    return total

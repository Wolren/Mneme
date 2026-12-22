"""Resumable ranged download for large dumps: plain GET stalls on some hosts."""

from __future__ import annotations

import os
import time

import requests

from mneme.core.http import user_agent

CHUNK = 8 << 20


def _headers() -> dict[str, str]:
    return {"User-Agent": user_agent()}


def remote_size(url: str) -> int:
    """Total size in bytes, or 0 when the server does not report it."""
    response = requests.head(url, headers=_headers(), timeout=30, allow_redirects=True)
    response.raise_for_status()
    return int(response.headers.get("content-length") or 0)


def fetch(url: str, dest: str, chunk: int = CHUNK, retries: int = 4) -> str:
    """Download with Range requests, resuming whatever sits in dest+'.part'."""
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    partial = dest + ".part"
    total = remote_size(url)
    started = time.time()

    while True:
        have = os.path.getsize(partial) if os.path.exists(partial) else 0
        if total and have >= total:
            break
        if not total and have:
            break
        try:
            headers = {**_headers(), "Range": f"bytes={have}-{have + chunk - 1}"}
            response = requests.get(url, headers=headers, timeout=120, stream=True)
            if response.status_code not in (200, 206):
                raise RuntimeError(f"HTTP {response.status_code}")
            written = 0
            with open(partial, "ab") as handle:
                for data in response.iter_content(1 << 16):
                    handle.write(data)
                    written += len(data)
            if written == 0:
                raise RuntimeError("empty range response")
        except Exception:
            retries -= 1
            if retries <= 0:
                raise
            time.sleep(2)
            continue

        have += written
        rate = have / max(time.time() - started, 1e-6) / 1e6
        print(f"{have / 1e6:8.1f} MB" + (f" / {total / 1e6:.1f}" if total else "") + f"  {rate:5.2f} MB/s", flush=True)

    os.replace(partial, dest)
    return dest

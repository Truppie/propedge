"""Small HTTP helper: one shared session, retries, and an on-disk JSON cache."""
from __future__ import annotations

import hashlib
import json
import os
import time

import requests

CACHE_DIR = os.environ.get("PROPEDGE_CACHE", os.path.join(os.path.expanduser("~"), ".cache", "propedge"))

_session = requests.Session()
_session.headers.update({"User-Agent": "propedge/0.1", "Accept": "application/json"})


def _cache_path(url: str, params: dict | None) -> str:
    key = hashlib.sha1((url + json.dumps(params or {}, sort_keys=True)).encode()).hexdigest()
    return os.path.join(CACHE_DIR, key[:2], key + ".json")


def get_json(url: str, params: dict | None = None, ttl: float = 0, retries: int = 4):
    """GET a JSON document. ttl > 0 serves a cached copy younger than ttl seconds."""
    path = _cache_path(url, params)
    if ttl > 0 and os.path.exists(path) and time.time() - os.path.getmtime(path) < ttl:
        try:
            with open(path) as f:
                return json.load(f)
        except (OSError, ValueError):
            pass

    last_err: Exception | None = None
    for attempt in range(retries):
        try:
            r = _session.get(url, params=params, timeout=25)
            if r.status_code == 429 or r.status_code >= 500:
                last_err = requests.HTTPError(f"{r.status_code} from {url}")
                time.sleep(1.5 * 2 ** attempt)
                continue
            if r.status_code >= 400:
                raise RuntimeError(f"HTTP {r.status_code} from {url}")
            data = r.json()
            break
        except (requests.ConnectionError, requests.Timeout) as e:
            last_err = e
            time.sleep(1.5 * 2 ** attempt)
    else:
        raise RuntimeError(f"request failed: {url} ({last_err})")

    if ttl > 0:
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            tmp = path + ".tmp"
            with open(tmp, "w") as f:
                json.dump(data, f)
            os.replace(tmp, path)
        except OSError:
            pass
    return data

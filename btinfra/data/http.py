"""
`get_json` — the shared HTTP-GET-with-retries used by every local service client.

btinfra talks to two separate local services, both with the same shape (GET,
JSON back, may be down):

    liveohlc  :8765  OHLCV bars + catalog   (data/api.py)
    feature   :8790  as-of feature values   (data/features.py)

They share this one client so retry/timeout/error behaviour is identical across
them. `service` only names the service in the "not reachable" message — pass the
one you are calling so a failure says which server to start.

Error mapping: 404 -> `DataNotFound` · connection failure or timeout (after
retries) -> `RuntimeError` naming the service · any other non-200 -> `RuntimeError`
carrying the response detail. 5xx and connection errors are retried with
exponential backoff; 404 is not (it is an answer, not a failure).
"""

from __future__ import annotations

import time

import requests

from .base import DataNotFound


def get_json(
    path: str,
    params=None,
    *,
    base_url: str,
    service: str = "API",
    timeout: float = 30.0,
    max_retries: int = 3,
) -> dict:
    """GET {base_url}{path} -> parsed JSON. See module docstring for error mapping."""
    base = base_url.rstrip("/")
    url = f"{base}{path}"
    delay = 0.5
    for attempt in range(max_retries):
        try:
            resp = requests.get(url, params=params, timeout=timeout)
        except (requests.exceptions.ConnectionError, requests.exceptions.Timeout) as e:
            if attempt < max_retries - 1:
                time.sleep(delay)
                delay *= 2
                continue
            raise RuntimeError(
                f"{service} not reachable at {base}. Is the server running? "
                f"(btinfra reads from these services only — there is no local fallback.)"
            ) from e
        if resp.status_code == 404:
            raise DataNotFound(_detail(resp, params))
        if resp.status_code >= 500 and attempt < max_retries - 1:
            time.sleep(delay)
            delay *= 2
            continue
        if resp.status_code != 200:
            raise RuntimeError(
                f"{service} error {resp.status_code} for {path}: {_detail(resp, params)}"
            )
        return resp.json()
    raise RuntimeError(f"{service} request to {url} failed")


def _detail(resp: requests.Response, params) -> str:
    try:
        return str(resp.json().get("detail", resp.text))
    except Exception:  # noqa: BLE001
        return resp.text or f"(no body) for {params}"

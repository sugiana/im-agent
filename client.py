from __future__ import annotations
import argparse
import json
import sys
from typing import Any
from urllib import (
    error,
    request,
    )


def send_message(
    url: str,
    method: str,
    to: str,
    message: str,
    request_id: int = 1,
    timeout: float = 60.0,
) -> tuple[int, Any]:
    payload = {
        "jsonrpc": "2.0",
        "method": method,
        "params": {
            "to": to,
            "message": message,
        },
        "id": request_id,
    }
    data = json.dumps(payload).encode("utf-8")
    req = request.Request(
        url,
        data=data,
        headers={"Content-Type": "application/json"},
        method="POST",
    )

    try:
        with request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            status = resp.status
    except error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        status = exc.code

    try:
        parsed: Any = json.loads(raw)
    except json.JSONDecodeError:
        parsed = raw

    return status, parsed


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Kirim pesan ke server im_agent melalui JSON-RPC 2.0.")
    parser.add_argument(
        "url", help="URL endpoint, misal http://127.0.0.1:6543/send")
    parser.add_argument(
        "method", help="Nama channel/method, misal wa atau telegram")
    parser.add_argument("to", help="Tujuan penerima pesan")
    parser.add_argument("message", help="Isi pesan yang akan dikirim")
    parser.add_argument(
        "--id",
        type=int,
        default=1,
        dest="request_id",
        help="ID request JSON-RPC (default: 1)",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=60.0,
        help="Timeout HTTP dalam detik (default: 60)",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)

    try:
        status, body = send_message(
            url=args.url,
            method=args.method,
            to=args.to,
            message=args.message,
            request_id=args.request_id,
            timeout=args.timeout,
        )
    except (error.URLError, TimeoutError) as exc:
        reason = getattr(exc, "reason", exc)
        print(f"Gagal menghubungi {args.url}: {reason}", file=sys.stderr)
        return 1

    if isinstance(body, (dict, list)):
        print(json.dumps(body, indent=2, ensure_ascii=False))
    elif body:
        print(body)

    if status >= 400:
        return 1
    if isinstance(body, dict) and "error" in body:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

from __future__ import annotations

import logging
import subprocess
from typing import Any, Callable

from jsonrpcserver import Error, InvalidParams, Result, Success, dispatch
from pyramid.request import Request
from pyramid.response import Response

from im_agent.runner import ChannelRunner


log = logging.getLogger(__name__)

ERR_COMMAND_FAILED = -32000
ERR_COMMAND_TIMEOUT = -32001
ERR_COMMAND_EXECUTION = -32002


def _decode_output(data: str | bytes | None) -> str:
    if data is None:
        return ""
    if isinstance(data, bytes):
        return data.decode("utf-8", errors="replace")
    return data


def _validate_to(to: Any) -> str | None:
    if isinstance(to, bool):
        return None
    if isinstance(to, int):
        return str(to)
    if isinstance(to, str):
        value = to.strip()
        if value:
            return value
    return None


def _validate_message(message: Any) -> str | None:
    if isinstance(message, str) and message != "":
        return message
    return None


def _make_channel_handler(
    runner: ChannelRunner,
    channel_name: str,
) -> Callable[[Any, Any], Result]:
    def handle(to: Any, message: Any) -> Result:
        normalized_to = _validate_to(to)
        if normalized_to is None:
            return InvalidParams("'to' must be a non-empty string or integer")

        normalized_message = _validate_message(message)
        if normalized_message is None:
            return InvalidParams("'message' must be a non-empty string")

        try:
            result = runner.send(
                channel_name=channel_name,
                to=normalized_to,
                message=normalized_message,
            )
        except subprocess.TimeoutExpired as exc:
            log.error(
                "Timeout executing channel=%s to=%s timeout=%.1fs",
                channel_name,
                normalized_to,
                runner.config.timeout,
            )
            return Error(
                ERR_COMMAND_TIMEOUT,
                "Command timed out",
                {
                    "timeout": runner.config.timeout,
                    "stdout": _decode_output(exc.stdout),
                    "stderr": _decode_output(exc.stderr),
                },
            )
        except OSError as exc:
            log.exception(
                "OS error executing channel=%s to=%s",
                channel_name,
                normalized_to,
            )
            return Error(
                ERR_COMMAND_EXECUTION,
                "Command execution error",
                {"error": str(exc)},
            )

        payload = {
            "returncode": result.returncode,
            "stdout": result.stdout,
            "stderr": result.stderr,
        }
        if result.returncode == 0:
            return Success(payload)

        return Error(ERR_COMMAND_FAILED, "Command failed", payload)

    handle.__name__ = f"send_{channel_name}"
    return handle


def build_rpc_methods(
        runner: ChannelRunner) -> dict[str, Callable[..., Result]]:
    return {
        channel_name: _make_channel_handler(runner, channel_name)
        for channel_name in runner.config.channels}


def send_view(request: Request) -> Response:
    try:
        body = request.body.decode("utf-8")
    except UnicodeDecodeError:
        response_body = (
            '{"jsonrpc": "2.0", "error": {"code": -32700, '
            '"message": "Parse error", "data": "Invalid UTF-8 body"}, '
            '"id": null}')
        return Response(
            body=response_body,
            content_type="application/json",
            charset="utf-8",
        )

    methods = request.registry["im_agent.methods"]
    response_body = dispatch(body, methods=methods)
    if not response_body:
        return Response(status=204)

    return Response(
        body=response_body,
        content_type="application/json",
        charset="utf-8",
    )

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import sys
import tempfile
import time
import unittest

import plaster
from webob import Request as WebObRequest

from im_agent import main
from im_agent.config import load_config
from im_agent.reader import ReaderWorker
from im_agent.runner import build_command
from im_agent.views import (
    ERR_COMMAND_EXECUTION,
    ERR_COMMAND_FAILED,
    ERR_COMMAND_TIMEOUT,
)


HELPER_SCRIPT = """#!/usr/bin/env python3
import json
import sys
import time

mode = sys.argv[1]

if mode == "ok":
    to, message = sys.argv[2], sys.argv[3]
    print(json.dumps({"to": to, "message": message}))
    sys.exit(0)
elif mode == "fail":
    to = sys.argv[2]
    print("partial output", file=sys.stdout)
    print(f"failed sending to {to}", file=sys.stderr)
    sys.exit(2)
elif mode == "sleep":
    to, message = sys.argv[2], sys.argv[3]
    delay = float(message)
    start = time.monotonic()
    time.sleep(delay)
    end = time.monotonic()
    print(json.dumps({"start": start, "end": end, "to": to}))
    sys.exit(0)
elif mode == "read_ok":
    print("noisy stdout that should be ignored")
    print("noisy stderr that should be ignored", file=sys.stderr)
    if len(sys.argv) > 2:
        with open(sys.argv[2], "a", encoding="utf-8") as fp:
            fp.write(f"{time.monotonic()}\\n")
    sys.exit(0)
elif mode == "read_fail":
    print("read error detail", file=sys.stderr)
    sys.exit(3)
elif mode == "read_sleep":
    delay = float(sys.argv[2])
    out_file = sys.argv[3]
    start = time.monotonic()
    time.sleep(delay)
    end = time.monotonic()
    with open(out_file, "a", encoding="utf-8") as fp:
        fp.write(json.dumps({"start": start, "end": end}) + "\\n")
    sys.exit(0)
else:
    print("unknown mode", file=sys.stderr)
    sys.exit(1)
"""


class TestConfigAndBuilder(unittest.TestCase):
    def test_load_config_parses_channels_readers_and_defaults(self) -> None:
        cfg = load_config(
            {
                "channel.wa": "/home/sugiana/bin/send-wa {to} {message}",
                "channel.read_wa": "/home/sugiana/bin/read-wa",
                "channel.telegram": (
                    "/home/sugiana/bin/send-telegram {to} {message}"),
                "channel.read_telegram": "/home/sugiana/bin/read-telegram",
                "reader.telegram.interval": "15",
                "reader.telegram.timeout": "8",
                "other.key": "ignored",
            }
        )
        self.assertEqual(cfg.timeout, 30.0)
        self.assertEqual(cfg.lock_dir, Path("/tmp"))
        self.assertEqual(set(cfg.channels.keys()), {"wa", "telegram"})
        self.assertEqual(set(cfg.readers.keys()), {"read_wa", "read_telegram"})
        self.assertEqual(
            cfg.channels["wa"].command_template,
            ("/home/sugiana/bin/send-wa", "{to}", "{message}"),
        )
        self.assertEqual(cfg.readers["read_wa"].target_channel, "wa")
        self.assertEqual(
            cfg.readers["read_wa"].lock_path,
            cfg.channels["wa"].lock_path,
        )
        self.assertEqual(cfg.readers["read_wa"].interval, 5.0)
        self.assertEqual(cfg.readers["read_wa"].timeout, 10.0)

        self.assertEqual(
            cfg.readers["read_telegram"].target_channel, "telegram")
        self.assertEqual(
            cfg.readers["read_telegram"].lock_path,
            cfg.channels["telegram"].lock_path,
        )
        self.assertEqual(cfg.readers["read_telegram"].interval, 15.0)
        self.assertEqual(cfg.readers["read_telegram"].timeout, 8.0)

    def test_load_config_invalid_timeout_or_interval(self) -> None:
        with self.assertRaises(ValueError):
            load_config({"command.timeout": "0"})
        with self.assertRaises(ValueError):
            load_config({"command.timeout": "abc"})
        with self.assertRaises(ValueError):
            load_config({"reader.interval": "-1"})
        with self.assertRaises(ValueError):
            load_config({"reader.timeout": "0"})

    def test_load_config_empty_channel_or_command(self) -> None:
        with self.assertRaises(ValueError):
            load_config({"channel.": "/bin/true"})
        with self.assertRaises(ValueError):
            load_config({"channel.read_": "/bin/true"})
        with self.assertRaises(ValueError):
            load_config({"channel.wa": "   "})

    def test_build_command_preserves_special_chars_and_prevents_double_sub(
        self,
    ) -> None:
        cmd = build_command(
            ("/usr/bin/send", "--to={to}", "{message}"),
            to="0812{message}",
            message='Halo "dunia"\n; rm -rf / $(id) {to}',
        )
        self.assertEqual(
            cmd,
            [
                "/usr/bin/send",
                "--to=0812{message}",
                'Halo "dunia"\n; rm -rf / $(id) {to}',
            ],
        )


class TestImAgentWsgi(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self.tmpdir.name)
        self.helper_path = self.tmp_path / "helper.py"
        self.helper_path.write_text(HELPER_SCRIPT, encoding="utf-8")

        py = sys.executable
        self.app = main(
            {},
            **{
                "channel.wa": f"{py} {self.helper_path} ok {{to}} {{message}}",
                "channel.telegram": (
                    f"{py} {self.helper_path} ok {{to}} {{message}}"),
                "channel.fail": (
                    f"{py} {self.helper_path} fail {{to}} {{message}}"),
                "channel.slow_wa": (
                    f"{py} {self.helper_path} sleep {{to}} {{message}}"),
                "channel.slow_tg": (
                    f"{py} {self.helper_path} sleep {{to}} {{message}}"),
                "channel.missing": (
                    f"{self.tmp_path}/does-not-exist {{to}} {{message}}"),
                "command.timeout": "0.5",
                "lock.dir": str(self.tmp_path / "locks"),
            },
        )

    def tearDown(self) -> None:
        self.app.registry["im_agent.readers"].stop()
        self.tmpdir.cleanup()

    def _post_rpc(self, payload: dict | str) -> tuple[int, dict | None]:
        raw = payload if isinstance(payload, str) else json.dumps(payload)
        req = WebObRequest.blank(
            "/send",
            POST=raw.encode("utf-8"),
            content_type="application/json",
        )
        resp = req.get_response(self.app)
        if not resp.body:
            return resp.status_int, None
        return resp.status_int, json.loads(resp.text)

    def test_wa_success_with_special_message(self) -> None:
        msg = 'Halo "user"\nbaris 2; echo $(whoami) & {to}'
        status, body = self._post_rpc(
            {
                "jsonrpc": "2.0",
                "method": "wa",
                "params": {"to": "08123456789", "message": msg},
                "id": 1,
            }
        )
        self.assertEqual(status, 200)
        assert body is not None
        self.assertEqual(body["jsonrpc"], "2.0")
        self.assertEqual(body["id"], 1)
        self.assertEqual(body["result"]["returncode"], 0)
        self.assertEqual(body["result"]["stderr"], "")
        parsed_stdout = json.loads(body["result"]["stdout"])
        self.assertEqual(parsed_stdout, {"to": "08123456789", "message": msg})

    def test_telegram_accepts_integer_chat_id_and_positional_params(
            self) -> None:
        status, body = self._post_rpc(
            {
                "jsonrpc": "2.0",
                "method": "telegram",
                "params": [-100123456789, "Halo Telegram"],
                "id": "req-2",
            }
        )
        self.assertEqual(status, 200)
        assert body is not None
        self.assertEqual(body["id"], "req-2")
        parsed_stdout = json.loads(body["result"]["stdout"])
        self.assertEqual(
            parsed_stdout,
            {"to": "-100123456789", "message": "Halo Telegram"},
        )

    def test_nonzero_exit_code_returns_jsonrpc_error_object(self) -> None:
        status, body = self._post_rpc(
            {
                "jsonrpc": "2.0",
                "method": "fail",
                "params": {"to": "0812", "message": "test"},
                "id": 3,
            }
        )
        self.assertEqual(status, 200)
        assert body is not None
        self.assertIn("error", body)
        self.assertNotIn("result", body)
        self.assertEqual(body["error"]["code"], ERR_COMMAND_FAILED)
        self.assertEqual(body["error"]["data"]["returncode"], 2)
        self.assertIn(
            "failed sending to 0812", body["error"]["data"]["stderr"])
        self.assertIn("partial output", body["error"]["data"]["stdout"])

    def test_timeout_returns_jsonrpc_error_object(self) -> None:
        status, body = self._post_rpc(
            {
                "jsonrpc": "2.0",
                "method": "slow_wa",
                "params": {"to": "0812", "message": "2.0"},
                "id": 4,
            }
        )
        self.assertEqual(status, 200)
        assert body is not None
        self.assertEqual(body["error"]["code"], ERR_COMMAND_TIMEOUT)
        self.assertEqual(body["error"]["data"]["timeout"], 0.5)

    def test_missing_binary_returns_jsonrpc_error_object(self) -> None:
        status, body = self._post_rpc(
            {
                "jsonrpc": "2.0",
                "method": "missing",
                "params": {"to": "0812", "message": "hello"},
                "id": 5,
            }
        )
        self.assertEqual(status, 200)
        assert body is not None
        self.assertEqual(body["error"]["code"], ERR_COMMAND_EXECUTION)

    def test_unknown_method_and_invalid_params_and_parse_error(self) -> None:
        _, body_unknown = self._post_rpc(
            {
                "jsonrpc": "2.0",
                "method": "sms",
                "params": {"to": "0812", "message": "hi"},
                "id": 6,
            }
        )
        assert body_unknown is not None
        self.assertEqual(body_unknown["error"]["code"], -32601)

        for bad_params in (
            {"to": "", "message": "hi"},
            {"to": True, "message": "hi"},
            {"to": "0812", "message": ""},
            {"to": "0812", "message": 123},
            {"to": "0812"},
        ):
            _, body_bad = self._post_rpc(
                {
                    "jsonrpc": "2.0",
                    "method": "wa",
                    "params": bad_params,
                    "id": 7,
                }
            )
            assert body_bad is not None
            self.assertEqual(
                body_bad["error"]["code"], -32602, msg=str(bad_params))

        _, body_parse = self._post_rpc("{broken json")
        assert body_parse is not None
        self.assertEqual(body_parse["error"]["code"], -32700)

    def test_notification_returns_204(self) -> None:
        status, body = self._post_rpc(
            {
                "jsonrpc": "2.0",
                "method": "wa",
                "params": {"to": "0812", "message": "fire and forget"},
            }
        )
        self.assertEqual(status, 204)
        self.assertIsNone(body)

    def test_same_channel_requests_are_serialized_by_lock(self) -> None:
        def call(req_id: int) -> dict:
            status, body = self._post_rpc(
                {
                    "jsonrpc": "2.0",
                    "method": "slow_wa",
                    "params": {"to": f"user-{req_id}", "message": "0.2"},
                    "id": req_id,
                }
            )
            self.assertEqual(status, 200)
            assert body is not None
            return json.loads(body["result"]["stdout"])

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(call, 1)
            f2 = pool.submit(call, 2)
            r1, r2 = f1.result(), f2.result()

        first, second = sorted([r1, r2], key=lambda item: item["start"])
        self.assertLessEqual(first["end"], second["start"] + 0.01)

    def test_different_channels_run_concurrently(self) -> None:
        def call(method: str) -> dict:
            status, body = self._post_rpc(
                {
                    "jsonrpc": "2.0",
                    "method": method,
                    "params": {"to": "target", "message": "0.2"},
                    "id": method,
                }
            )
            self.assertEqual(status, 200)
            assert body is not None
            return json.loads(body["result"]["stdout"])

        t0 = time.monotonic()
        with ThreadPoolExecutor(max_workers=2) as pool:
            f_wa = pool.submit(call, "slow_wa")
            f_tg = pool.submit(call, "slow_tg")
            r_wa, r_tg = f_wa.result(), f_tg.result()
        elapsed = time.monotonic() - t0

        self.assertLess(elapsed, 0.38)
        self.assertLess(
            max(r_wa["start"], r_tg["start"]), min(r_wa["end"], r_tg["end"]))


class TestBackgroundReaders(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self.tmpdir.name)
        self.helper_path = self.tmp_path / "helper.py"
        self.helper_path.write_text(HELPER_SCRIPT, encoding="utf-8")

    def tearDown(self) -> None:
        self.tmpdir.cleanup()

    def test_reader_silent_on_success_and_logs_on_failure_timeout_and_oserror(
        self,
    ) -> None:
        py = sys.executable
        cfg = load_config(
            {
                "channel.read_ok": f"{py} {self.helper_path} read_ok",
                "channel.read_fail": f"{py} {self.helper_path} read_fail",
                "channel.read_slow": (
                    f"{py} {self.helper_path} read_sleep 2.0 "
                    f"{self.tmp_path / 'slow.log'}"),
                "channel.read_missing": f"{self.tmp_path}/no-such-reader",
                "reader.timeout": "0.2",
                "lock.dir": str(self.tmp_path / "locks"),
            }
        )

        with self.assertNoLogs("im_agent.reader", level="DEBUG"):
            rc = ReaderWorker(cfg.readers["read_ok"]).run_once()
        self.assertEqual(rc, 0)

        with self.assertLogs("im_agent.reader", level="ERROR") as fail_logs:
            rc = ReaderWorker(cfg.readers["read_fail"]).run_once()
        self.assertEqual(rc, 3)
        self.assertTrue(any(
            "returncode=3" in line for line in fail_logs.output))
        self.assertTrue(any(
            "read error detail" in line for line in fail_logs.output))

        with self.assertLogs("im_agent.reader", level="ERROR") as timeout_logs:
            rc = ReaderWorker(cfg.readers["read_slow"]).run_once()
        self.assertIsNone(rc)
        self.assertTrue(any(
            "timed out" in line for line in timeout_logs.output))

        with self.assertLogs("im_agent.reader", level="ERROR") as err_logs:
            rc = ReaderWorker(cfg.readers["read_missing"]).run_once()
        self.assertIsNone(rc)
        self.assertTrue(any(
            "execution error" in line for line in err_logs.output))

    def test_reader_runs_periodically_and_is_not_exposed_as_rpc_method(
            self) -> None:
        py = sys.executable
        stamp_file = self.tmp_path / "read_runs.txt"
        app = main(
            {},
            **{
                "channel.wa": f"{py} {self.helper_path} ok {{to}} {{message}}",
                "channel.read_wa": (
                    f"{py} {self.helper_path} read_ok {stamp_file}"),
                "reader.interval": "0.05",
                "reader.timeout": "2",
                "lock.dir": str(self.tmp_path / "locks"),
            },
        )
        try:
            # Verify read_wa is NOT exposed on /send
            req = WebObRequest.blank(
                "/send",
                POST=json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "method": "read_wa",
                        "params": {"to": "0812", "message": "hi"},
                        "id": 1,
                    }
                ).encode("utf-8"),
                content_type="application/json",
            )
            resp = req.get_response(app)
            body = json.loads(resp.text)
            self.assertEqual(body["error"]["code"], -32601)

            # Wait for at least 2 periodic executions
            deadline = time.monotonic() + 2.0
            runs = []
            while time.monotonic() < deadline:
                if stamp_file.exists():
                    runs = [
                        line
                        for line in stamp_file.read_text(
                            encoding="utf-8").splitlines()
                        if line.strip()
                    ]
                    if len(runs) >= 2:
                        break
                time.sleep(0.02)
            self.assertGreaterEqual(len(runs), 2)
        finally:
            app.registry["im_agent.readers"].stop()

    def test_read_wa_and_send_wa_share_lock_while_telegram_runs_concurrently(
        self,
    ) -> None:
        py = sys.executable
        wa_read_log = self.tmp_path / "wa_read.log"
        tg_read_log = self.tmp_path / "tg_read.log"
        app = main(
            {},
            **{
                "channel.wa": (
                    f"{py} {self.helper_path} sleep {{to}} {{message}}"),
                "channel.read_wa": (
                    f"{py} {self.helper_path} read_sleep 0.2 {wa_read_log}"),
                "channel.telegram": (
                    f"{py} {self.helper_path} sleep {{to}} {{message}}"),
                "channel.read_telegram": (
                    f"{py} {self.helper_path} read_sleep 0.2 {tg_read_log}"),
                # Large interval so background loop doesn't fire during manual
                # run_once()
                "reader.interval": "60",
                "reader.timeout": "5",
                "command.timeout": "5",
                "lock.dir": str(self.tmp_path / "locks"),
            },
        )
        try:
            readers = app.registry["im_agent.readers"]
            wa_worker = readers.workers["read_wa"]
            tg_worker = readers.workers["read_telegram"]

            def send(channel: str) -> dict:
                req = WebObRequest.blank(
                    "/send",
                    POST=json.dumps(
                        {
                            "jsonrpc": "2.0",
                            "method": channel,
                            "params": {"to": "target", "message": "0.2"},
                            "id": 1,
                        }
                    ).encode("utf-8"),
                    content_type="application/json",
                )
                resp = req.get_response(app)
                return json.loads(json.loads(resp.text)["result"]["stdout"])

            # 1) send-wa and read-wa MUST NOT overlap
            with ThreadPoolExecutor(max_workers=2) as pool:
                f_send = pool.submit(send, "wa")
                f_read = pool.submit(wa_worker.run_once)
                send_timing = f_send.result()
                self.assertEqual(f_read.result(), 0)

            read_timing = json.loads(wa_read_log.read_text(
                encoding="utf-8").strip())
            first, second = sorted(
                [send_timing, read_timing],
                key=lambda item: item["start"],
            )
            self.assertLessEqual(first["end"], second["start"] + 0.01)

            # 2) read-wa and read-telegram MUST run concurrently (separate
            # locks)
            wa_read_log.unlink()
            t0 = time.monotonic()
            with ThreadPoolExecutor(max_workers=2) as pool:
                f_rwa = pool.submit(wa_worker.run_once)
                f_rtg = pool.submit(tg_worker.run_once)
                self.assertEqual(f_rwa.result(), 0)
                self.assertEqual(f_rtg.result(), 0)
            elapsed = time.monotonic() - t0
            self.assertLess(elapsed, 0.38)
            rwa_timing = json.loads(
                wa_read_log.read_text(encoding="utf-8").strip())
            rtg_timing = json.loads(
                tg_read_log.read_text(encoding="utf-8").strip())
            self.assertLess(
                max(rwa_timing["start"], rtg_timing["start"]),
                min(rwa_timing["end"], rtg_timing["end"]),
            )
        finally:
            readers.stop()


class TestPasteDeployConfig(unittest.TestCase):
    def test_development_and_production_ini_load_via_plaster(self) -> None:
        repo_root = Path(__file__).resolve().parent.parent
        for ini_name in ("development.ini", "production.ini"):
            loader = plaster.get_loader(str(repo_root / ini_name))
            wsgi_app = loader.get_wsgi_app()
            try:
                self.assertTrue(callable(wsgi_app))
                app_config = wsgi_app.registry["im_agent.config"]
                self.assertIn("wa", app_config.channels)
                self.assertIn("telegram", app_config.channels)
                self.assertNotIn("read_wa", app_config.channels)
                self.assertIn("read_wa", app_config.readers)
                self.assertEqual(app_config.readers["read_wa"].interval, 5.0)
                self.assertEqual(app_config.readers["read_wa"].timeout, 10.0)
                self.assertEqual(
                    app_config.readers["read_wa"].lock_path,
                    app_config.channels["wa"].lock_path,
                )
            finally:
                wsgi_app.registry["im_agent.readers"].stop()


if __name__ == "__main__":
    unittest.main()

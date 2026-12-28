from __future__ import annotations

from datetime import (
    datetime,
    timedelta,
    )
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from sqlalchemy import (
    inspect,
    select,
    )
from sqlalchemy.orm import Session

import common_reply
from chat_history import (
    ChatMessage,
    get_recent_messages,
    load_history_config,
    save_exchange,
    )
from db import (
    create_db_engine,
    dispose_engines,
    )
from init_db import init_db


class TestChatHistory(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.tmp = Path(self.tmpdir.name)
        self.db_url = f"sqlite:///{self.tmp / 'chat.db'}"
        self.engine = create_db_engine(self.db_url)
        init_db(self.engine)

    def tearDown(self) -> None:
        dispose_engines()
        self.engine.dispose()
        self.tmpdir.cleanup()

    def test_engine_from_config_respects_sqlalchemy_options(self) -> None:
        engine = create_db_engine({
            "sqlalchemy.url": self.db_url,
            "sqlalchemy.echo": "true",
        })
        try:
            self.assertTrue(engine.echo)
        finally:
            engine.dispose()

    def test_init_db_creates_both_tables(self) -> None:
        tables = set(inspect(self.engine).get_table_names())
        self.assertIn("reminders", tables)
        self.assertIn("chat_messages", tables)

    def test_24h_filter_keeps_archive_and_respects_max_messages(self) -> None:
        now = datetime(2026, 12, 28, 19, 0, 0)
        with Session(self.engine) as session:
            # Older than 24 hours -> archived, excluded from prompt
            save_exchange(
                session,
                channel="wa",
                recipient="628111",
                user_message="Pesan kemarin sekali",
                assistant_message="Balasan kemarin sekali",
                user_at=now - timedelta(hours=25),
                assistant_at=now - timedelta(hours=25),
            )
            # Within 24 hours: 3 exchanges (6 messages)
            for idx in range(1, 4):
                ts = now - timedelta(hours=4 - idx)
                save_exchange(
                    session,
                    channel="wa",
                    recipient="628111",
                    user_message=f"Tanya {idx}",
                    assistant_message=f"Jawab {idx}",
                    user_at=ts,
                    assistant_at=ts,
                )
            # Another channel & another user should never leak
            save_exchange(
                session,
                channel="telegram",
                recipient="628111",
                user_message="Dari telegram",
                assistant_message="Balas telegram",
                user_at=now - timedelta(minutes=5),
                assistant_at=now - timedelta(minutes=5),
            )
            save_exchange(
                session,
                channel="wa",
                recipient="628222",
                user_message="User lain",
                assistant_message="Balas user lain",
                user_at=now - timedelta(minutes=5),
                assistant_at=now - timedelta(minutes=5),
            )

            # All recent within 24h (max_messages=20) -> 6 messages in order
            recent = get_recent_messages(
                session,
                channel="wa",
                recipient="628111",
                now=now,
                history_hours=24,
                max_messages=20,
            )
            self.assertEqual(
                recent,
                [
                    {"role": "user", "content": "Tanya 1"},
                    {"role": "assistant", "content": "Jawab 1"},
                    {"role": "user", "content": "Tanya 2"},
                    {"role": "assistant", "content": "Jawab 2"},
                    {"role": "user", "content": "Tanya 3"},
                    {"role": "assistant", "content": "Jawab 3"},
                ],
            )

            # Cap at max_messages=4 -> last 2 exchanges chronologically
            capped = get_recent_messages(
                session,
                channel="wa",
                recipient="628111",
                now=now,
                history_hours=24,
                max_messages=4,
            )
            self.assertEqual(
                capped,
                [
                    {"role": "user", "content": "Tanya 2"},
                    {"role": "assistant", "content": "Jawab 2"},
                    {"role": "user", "content": "Tanya 3"},
                    {"role": "assistant", "content": "Jawab 3"},
                ],
            )

            # Archive still intact in DB (8 rows for wa/628111)
            all_rows = session.scalars(
                select(ChatMessage).where(
                    ChatMessage.channel == "wa",
                    ChatMessage.recipient == "628111",
                )
            ).all()
            self.assertEqual(len(all_rows), 8)

    def test_zero_limits_return_empty_history_and_invalid_config_fails(
        self,
    ) -> None:
        now = datetime(2026, 12, 28, 19, 0, 0)
        with Session(self.engine) as session:
            save_exchange(
                session,
                channel="wa",
                recipient="628111",
                user_message="Halo",
                assistant_message="Hai",
                user_at=now - timedelta(minutes=1),
            )
            self.assertEqual(
                get_recent_messages(
                    session,
                    channel="wa",
                    recipient="628111",
                    now=now,
                    history_hours=0,
                    max_messages=20,
                ),
                [],
            )
            self.assertEqual(
                get_recent_messages(
                    session,
                    channel="wa",
                    recipient="628111",
                    now=now,
                    history_hours=24,
                    max_messages=0,
                ),
                [],
            )

        with self.assertRaises(ValueError):
            load_history_config({
                "sqlalchemy.url": self.db_url,
                "reply.history_hours": "-1",
            })
        with self.assertRaises(ValueError):
            load_history_config({
                "sqlalchemy.url": self.db_url,
                "reply.history_max_messages": "-5",
            })

    def test_common_reply_persists_across_calls_and_skips_on_error(
        self,
    ) -> None:
        cf = {
            "sqlalchemy.url": self.db_url,
            "openai.url": "https://example.invalid/v1",
            "openai.model": "test-model",
            "openai.api_key": "secret",
            "reply.history_hours": "24",
            "reply.history_max_messages": "4",
            "scheduler.timezone": "Asia/Jakarta",
        }
        seen_prompts: list[list[dict]] = []

        def fake_completions(
            base_url, model, messages, tools=None, api_key=None,
            tool_context=None,
        ):
            seen_prompts.append(list(messages))
            last_text = messages[-1]["content"]
            if last_text == "ERROR":
                raise RuntimeError("API down")
            return f"Balas: {last_text}"

        t0 = datetime(2026, 12, 28, 10, 0, 0)
        with patch.object(common_reply, "completions", fake_completions):
            with patch.object(common_reply, "now_local", return_value=t0):
                ans1 = common_reply.send(cf, "628111", "Halo 1", channel="wa")
            self.assertEqual(ans1, "Balas: Halo 1")

            # Simulate restart by clearing cached engines
            dispose_engines()

            # Failed call must not persist dangling user message
            t1 = datetime(2026, 12, 28, 11, 0, 0)
            with patch.object(common_reply, "now_local", return_value=t1):
                with self.assertRaises(RuntimeError):
                    common_reply.send(cf, "628111", "ERROR", channel="wa")

            # Second successful call within 24h receives only Halo 1 exchange
            t2 = datetime(2026, 12, 28, 12, 0, 0)
            with patch.object(common_reply, "now_local", return_value=t2):
                ans2 = common_reply.send(cf, "628111", "Halo 2", channel="wa")
            self.assertEqual(ans2, "Balas: Halo 2")
            self.assertEqual(seen_prompts[-1][0]["role"], "system")
            self.assertEqual(
                seen_prompts[-1][1:],
                [
                    {"role": "user", "content": "Halo 1"},
                    {"role": "assistant", "content": "Balas: Halo 1"},
                    {"role": "user", "content": "Halo 2"},
                ],
            )

            # Call 25 hours later starts fresh context (old ones archived)
            t3 = datetime(2026, 12, 29, 13, 0, 0)
            with patch.object(common_reply, "now_local", return_value=t3):
                ans3 = common_reply.send(cf, "628111", "Halo 3", channel="wa")
            self.assertEqual(ans3, "Balas: Halo 3")
            self.assertEqual(seen_prompts[-1][0]["role"], "system")
            self.assertEqual(
                seen_prompts[-1][1:],
                [{"role": "user", "content": "Halo 3"}],
            )


if __name__ == "__main__":
    unittest.main()

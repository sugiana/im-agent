from __future__ import annotations

from sqlalchemy.orm import Session

from ai_completions import send as completions
from ai_tools import TOOLS
from chat_history import (
    get_recent_messages,
    load_history_config,
    save_exchange,
    )
from db import (
    get_engine,
    now_local,
    )


SYSTEM_PROMPT = (
    "Pesan balasan akan ditampilkan di aplikasi chat (WhatsApp/Telegram). "
    "JANGAN gunakan tabel Markdown atau karakter '|' sebagai pembatas kolom. "
    "Jika menampilkan daftar (termasuk daftar jadwal/pengingat), selalu "
    "gunakan format daftar bernomor (1., 2., dst.) yang rapi dan mudah "
    "dibaca di layar HP."
)


def send(cf: dict, user: str, message: str, channel: str = 'wa') -> str:
    recipient = str(user)
    cfg = load_history_config(cf)
    engine = get_engine(cf)
    user_at = now_local(cfg.timezone)

    with Session(engine) as session:
        history = get_recent_messages(
            session,
            channel=channel,
            recipient=recipient,
            now=user_at,
            history_hours=cfg.history_hours,
            max_messages=cfg.max_messages,
        )

    messages = [dict(role='system', content=SYSTEM_PROMPT)]
    messages.extend(history)
    messages.append(dict(role='user', content=message))
    tool_context = dict(cf=cf, channel=channel, recipient=recipient)
    answer = completions(
        cf['openai.url'], cf['openai.model'], messages, TOOLS,
        cf['openai.api_key'], tool_context=tool_context)

    if answer is not None:
        assistant_at = now_local(cfg.timezone)
        with Session(engine) as session:
            save_exchange(
                session,
                channel=channel,
                recipient=recipient,
                user_message=message,
                assistant_message=answer,
                user_at=user_at,
                assistant_at=assistant_at,
            )

    return answer

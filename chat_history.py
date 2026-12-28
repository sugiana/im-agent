from __future__ import annotations

from dataclasses import dataclass
from datetime import (
    datetime,
    timedelta,
    )
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import (
    DateTime,
    Index,
    Integer,
    String,
    Text,
    select,
    )
from sqlalchemy.orm import (
    Mapped,
    Session,
    mapped_column,
    )

from db import (
    Base,
    DEFAULT_TIMEZONE,
    get_db_url,
    )


DEFAULT_HISTORY_HOURS = 24.0
DEFAULT_HISTORY_MAX_MESSAGES = 20


class ChatMessage(Base):
    __tablename__ = "chat_messages"
    __table_args__ = (
        Index(
            "ix_chat_messages_owner_created",
            "channel",
            "recipient",
            "created_at",
        ),
    )

    id: Mapped[int] = mapped_column(
        Integer, primary_key=True, autoincrement=True)
    channel: Mapped[str] = mapped_column(String(64), nullable=False)
    recipient: Mapped[str] = mapped_column(String(128), nullable=False)
    role: Mapped[str] = mapped_column(String(16), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)


@dataclass(frozen=True)
class HistoryConfig:
    db_url: str
    history_hours: float
    max_messages: int
    timezone: str


def load_history_config(settings: dict[str, Any]) -> HistoryConfig:
    db_url = get_db_url(settings)

    raw_hours = str(
        settings.get("reply.history_hours", DEFAULT_HISTORY_HOURS)
    ).strip()
    try:
        history_hours = float(raw_hours)
    except ValueError as exc:
        raise ValueError(
            f"Nilai 'reply.history_hours' tidak valid: {raw_hours}"
        ) from exc
    if history_hours < 0:
        raise ValueError("Nilai 'reply.history_hours' harus >= 0.")

    raw_max = str(
        settings.get(
            "reply.history_max_messages",
            DEFAULT_HISTORY_MAX_MESSAGES,
        )
    ).strip()
    try:
        max_messages = int(raw_max)
    except ValueError as exc:
        raise ValueError(
            f"Nilai 'reply.history_max_messages' tidak valid: {raw_max}"
        ) from exc
    if max_messages < 0:
        raise ValueError("Nilai 'reply.history_max_messages' harus >= 0.")

    tz_name = str(
        settings.get("scheduler.timezone", DEFAULT_TIMEZONE)
    ).strip() or DEFAULT_TIMEZONE
    ZoneInfo(tz_name)

    return HistoryConfig(
        db_url=db_url,
        history_hours=history_hours,
        max_messages=max_messages,
        timezone=tz_name,
    )


def get_recent_messages(
    session: Session,
    *,
    channel: str,
    recipient: str,
    now: datetime,
    history_hours: float = DEFAULT_HISTORY_HOURS,
    max_messages: int = DEFAULT_HISTORY_MAX_MESSAGES,
) -> list[dict[str, str]]:
    if history_hours <= 0 or max_messages <= 0:
        return []

    cutoff = now - timedelta(hours=history_hours)
    stmt = (
        select(ChatMessage)
        .where(
            ChatMessage.channel == str(channel).strip(),
            ChatMessage.recipient == str(recipient).strip(),
            ChatMessage.created_at >= cutoff,
        )
        .order_by(ChatMessage.created_at.desc(), ChatMessage.id.desc())
        .limit(max_messages)
    )
    rows = list(session.scalars(stmt).all())
    rows.reverse()
    return [dict(role=row.role, content=row.content) for row in rows]


def save_exchange(
    session: Session,
    *,
    channel: str,
    recipient: str,
    user_message: str,
    assistant_message: str,
    user_at: datetime,
    assistant_at: datetime | None = None,
) -> tuple[ChatMessage, ChatMessage]:
    clean_channel = str(channel).strip()
    clean_recipient = str(recipient).strip()
    reply_at = assistant_at if assistant_at is not None else user_at

    user_row = ChatMessage(
        channel=clean_channel,
        recipient=clean_recipient,
        role="user",
        content=user_message,
        created_at=user_at,
    )
    assistant_row = ChatMessage(
        channel=clean_channel,
        recipient=clean_recipient,
        role="assistant",
        content=assistant_message,
        created_at=reply_at,
    )
    session.add(user_row)
    session.flush()
    session.add(assistant_row)
    session.commit()
    return user_row, assistant_row

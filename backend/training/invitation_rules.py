"""Live general-link rules. Copied personal invitation limits are never authoritative."""

from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True)
class Rules:
    max_attempts: int
    attempt_reset_minutes: int
    retry_interval_minutes: int
    starts_at: datetime | None
    ends_at: datetime | None


def general_rules(link):
    exam = link.exam
    source = link if link.own_rules else exam
    starts = [exam.starts_at, link.starts_at if link.own_rules else None]
    ends = [exam.ends_at, link.expires_at if link.own_rules else None]
    return Rules(
        source.max_attempts, source.attempt_reset_minutes, source.retry_interval_minutes,
        max((date for date in starts if date), default=None),
        min((date for date in ends if date), default=None),
    )


def invitation_rules(invitation):
    return general_rules(invitation.general) if invitation.general_id else invitation.exam

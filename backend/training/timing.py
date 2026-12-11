"""Untimed attempt deadlines and their public representation."""

from datetime import datetime, timezone


NO_TIME_LIMIT = datetime(9999, 1, 1, tzinfo=timezone.utc)


def sync_untimed_attempt_deadlines(exam_id, old, new, duration_minutes):
    """Move running untimed deadlines after a closing-time edit, under the exam lock.

    Only sentinel deadlines and (for a currently untimed exam) deadlines equal to
    the previous closing time follow the edit. Expired attempts stay expired.
    """
    from django.utils import timezone as django_timezone

    from .models import Attempt

    if old == new:
        return 0
    running = Attempt.objects.filter(
        exam_id=exam_id, status="in_progress", deadline__gt=django_timezone.now()
    )
    moved = 0
    if new is not None:
        moved += running.filter(deadline=NO_TIME_LIMIT).update(deadline=new)
    if duration_minutes == 0 and old is not None:
        moved += running.filter(deadline=old).update(
            deadline=new if new is not None else NO_TIME_LIMIT
        )
    return moved


def public_deadline(deadline, *, isoformat=False):
    """Render real deadlines normally and untimed deadlines as null."""
    if deadline is None or deadline == NO_TIME_LIMIT:
        return None
    return deadline.isoformat() if isoformat else deadline

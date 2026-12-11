"""Availability shared by account and link readers; reads never create identities."""
from django.db.models import F
from django.utils import timezone

from .models import Attempt


def phase_from_attempts(attempts, now):
    """A quiz that was started counts as being taken until it has a result.

    Leaving an internal sitting does not end it: the questions were seen, so what is
    closed during the quiz stays closed until the quiz is finished. A left sitting stops
    counting only when it can no longer be taken up: its time is over and the quiz has closed.
    """
    taken = False
    for attempt in attempts:
        if attempt.status != 'in_progress':
            taken = True
        elif attempt.deadline > now:
            return 'during'
        elif attempt.style == 'standard' or attempt.reopen_count > 0:
            taken = True  # Its time is over: it is submitted as it stands.
        elif not (attempt.quiz_ends_at and attempt.quiz_ends_at <= now):
            return 'during'  # Time ran out while away; the quiz is open, so it can be started again.
    return 'after' if taken else 'before'


def phase(course, identity=None, *, user=None, timings=None, now=None):
    if timings is not None and all(timing == 'always' for timing in timings):
        return 'before'
    if identity is None and user is None:
        return 'before'
    # course_queryset(user) loads linked_assessments with that same person's attempts.
    if identity is None and hasattr(course, 'linked_assessments'):
        return phase_from_attempts(
            (attempt for exam in course.linked_assessments for attempt in exam.user_attempts),
            now or timezone.now(),
        )
    # Joining on user avoids an identity lookup and never creates an identity.
    who = {'identity': identity} if identity is not None else {'identity__user': user}
    attempts = Attempt.objects.filter(
        exam__assessment_links__course=course, **who,
    ).only('status', 'deadline', 'style', 'reopen_count').annotate(quiz_ends_at=F('exam__ends_at'))
    return phase_from_attempts(attempts, now or timezone.now())


def is_open(timing, current_phase):
    return (timing == 'always' or timing == current_phase or
            (timing == 'outside' and current_phase != 'during'))


def state(timing, current_phase):
    if is_open(timing, current_phase):
        return 'open'
    if timing == 'after':
        return 'later'
    if timing == 'outside':
        return 'during'
    return 'closed'


def effective(timing, override='set'):
    return timing if override == 'set' else override


def lessons_state(course, user):
    from .access import manages_course
    if manages_course(user, course):
        return 'open'
    return state(course.content_timing, phase(course, user=user, timings=[course.content_timing]))

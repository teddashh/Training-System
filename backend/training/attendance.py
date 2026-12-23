"""Session attendance evidence and organizer decisions."""
from django.db import transaction
from django.db.models import Case, F, OuterRef, Q, Subquery, When
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied, ValidationError

from .access import manages_course
from .i18n import translate
from .models import Course, CourseSession, Enrollment
from .services import audit


def effective(row):
    return row.attendance or ('present' if row.attended_at else '')


def _unmarked_onsite(enrollments):
    return enrollments.filter(
        course__venue='onsite', course__delivery_mode='scheduled', status='approved',
        attendance='', attended_at=None,
    )


def complete_ended_sessions(enrollments=None, now=None):
    """Check for completion with a SELECT, then persist it in one idempotent UPDATE.

    Idle reads never take a database write lock, including on SQLite.
    Present evidence owns its original completion timestamp and is never rewritten.
    The correlated subquery permits assigning a related field on both SQLite and PostgreSQL.
    """
    rows = Enrollment.objects.all() if enrollments is None else enrollments
    present = Q(attendance='present') | Q(attendance='', attended_at__isnull=False)
    rows = rows.filter(
        course__venue='onsite', course__delivery_mode='scheduled', status='approved',
        session__cancelled=False, session__ends_at__lte=now or timezone.now(),
    ).exclude(attendance='absent').exclude(
        Q(progress=100, progress_known=True, completed_at__isnull=False)
        & (present | Q(completed_at=F('session__ends_at'))),
    )
    if not rows.exists():
        return 0
    return rows.update(progress=100, progress_known=True, completed_at=Case(
        When(present & Q(progress=100, completed_at__isnull=False), then=F('completed_at')),
        default=Subquery(CourseSession.objects.filter(pk=OuterRef('session_id')).order_by().values('ends_at')[:1]),
    ))


def reconcile_session_completion(enrollments, now=None):
    """After a session mutation, revoke only automatic completion, then reapply R1.

    Admission changes alone must retain past completion. Present evidence, including
    legacy attended_at evidence, is excluded along with non-approved enrollment history.
    """
    now = now or timezone.now()
    reset = _unmarked_onsite(enrollments).exclude(
        session__cancelled=False, session__ends_at__lte=now,
    ).exclude(progress=0, progress_known=True, completed_at=None).update(
        progress=0, progress_known=True, completed_at=None,
    )
    return reset + complete_ended_sessions(enrollments, now)


def record_content_access(user, course):
    """Automatic attendance evidence for online scheduled sessions.

    Callers have already checked learning access. Idempotent: one conditional UPDATE that
    matches only the learner's approved, running, not-yet-recorded session. No course lock,
    so SCORM asset requests from many learners never queue behind each other.
    """
    if course.delivery_mode != 'scheduled' or course.venue != 'online':
        return
    now = timezone.now()
    count = Enrollment.objects.filter(
        user=user, course=course, status='approved', attended_at=None,
        session__cancelled=False, session__starts_at__lte=now, session__ends_at__gt=now,
    ).update(attended_at=now)
    if count:
        audit(user, 'course.attendance_recorded', course.pk, {'user': user.pk, 'count': count})


def session_for_manager(user, course_id, session_id, lock=False, *, allow_teaching=False):
    from .teaching import can_take_attendance
    course = get_object_or_404(Course.objects.select_for_update() if lock else Course.objects.all(), pk=course_id)
    limited = not manages_course(user, course)
    if limited and not (allow_teaching and can_take_attendance(user, course)):
        raise PermissionDenied()
    session = get_object_or_404(CourseSession.objects.select_related('course'), pk=session_id, course=course)
    if limited and session.cancelled:
        raise PermissionDenied()
    return session


def attendance_rows(session, limited_to):
    rows = session.enrollments.filter(status='approved')
    # A teaching assignment must never let someone certify their own attendance.
    return rows.exclude(user=limited_to) if limited_to is not None else rows


def attendance_data(session, user=None):
    from .enrollments import enrollment_data
    limited = user is not None and not manages_course(user, session.course)
    if not limited:
        complete_ended_sessions(session.course.enrollments.all())
    rows = attendance_rows(session, user if limited else None).select_related(
        'user', 'session', 'course').order_by('user__display_name', 'user__username', 'pk')
    counts = {'present': 0, 'absent': 0, 'no_record': 0}
    result = []
    for row in rows:
        counts[effective(row) or 'no_record'] += 1
        if limited:
            result.append({'id': row.id, 'person': row.user.display_name or row.user.username,
                           'attendance': row.attendance, 'effective_attendance': effective(row)})
            continue
        result.append({**enrollment_data(row), 'person': row.user.display_name or row.user.username,
                       'department': row.user.department, 'employee_id': row.user.employee_id})
    return {'counts': counts, 'results': result, 'can_mark': timezone.now() >= session.starts_at and not session.cancelled}


class AttendanceInput(serializers.Serializer):
    enrollment = serializers.IntegerField(min_value=1, required=False)
    attendance = serializers.ChoiceField(choices=['', 'present', 'absent'])
    all_present = serializers.BooleanField(default=False)

    def validate(self, data):
        if data['all_present']:
            if data.get('enrollment') or data['attendance'] != 'present':
                raise ValidationError(translate('Choose a person or mark all present.'))
        elif not data.get('enrollment'):
            raise ValidationError(translate('Choose a person or mark all present.'))
        return data


@transaction.atomic
def mark_attendance(user, course_id, session_id, data):
    session = session_for_manager(user, course_id, session_id, lock=True, allow_teaching=True)
    now = timezone.now()
    if now < session.starts_at or session.cancelled:
        raise ValidationError(translate('Attendance can be marked from the session start for an active session.'))
    form = AttendanceInput(data=data)
    form.is_valid(raise_exception=True)
    values = form.validated_data
    limited = not manages_course(user, session.course)
    if values['all_present'] and limited:
        raise PermissionDenied()
    rows = attendance_rows(session, user if limited else None)
    if not values['all_present']:
        rows = [get_object_or_404(rows, pk=values['enrollment'])]
    count = 0
    for row in rows:
        row.attendance = values['attendance']
        row.attendance_marked_by = user if row.attendance else None
        row.attendance_marked_at = now if row.attendance else None
        fields = ['attendance', 'attendance_marked_by', 'attendance_marked_at', 'revision', 'updated_at']
        if session.course.venue == 'onsite':
            fields += ['progress_known', 'progress', 'completed_at']
            row.progress_known = True
            present = effective(row) == 'present'
            ended = (session.course.delivery_mode == 'scheduled' and session.ends_at <= now
                     and effective(row) != 'absent')
            row.progress = 100 if present or ended else 0
            row.completed_at = (min(session.ends_at, now) if present else session.ends_at) if row.progress == 100 else None
        row.revision += 1
        row.save(update_fields=fields)
        count += 1
    audit(user, 'course.attendance_marked', session.pk, {
        'course': session.course_id, 'count': count,
        **({'enrollment': values['enrollment']} if values.get('enrollment') else {}),
    })
    return attendance_data(session, user)

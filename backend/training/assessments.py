"""Assessment listing and safe course-side summaries; no question content."""
from django.db.models import Count, Exists, F, OuterRef, Prefetch, Q
from django.utils import timezone

from .access import manages_exam
from .models import (
    Attempt,
    AttemptBudget,
    CourseAssessment,
    Exam,
    GeneralInvitation,
    Invitation,
)
from .services import exam_opens_for, visible_exam


def exam_queryset(user):
    from .versioning import annotate_current_version
    return annotate_current_version(Exam.objects.all()).annotate(fixed_count=Count('questions', filter=Q(questions__pool=''), distinct=True)).prefetch_related(
        Prefetch('assessment_links', queryset=CourseAssessment.objects.select_related('course')),
        Prefetch('attemptbudget_set', queryset=AttemptBudget.objects.filter(identity__user=user), to_attr='user_budgets'),
        Prefetch('attempt_set', queryset=Attempt.objects.filter(identity__user=user).only(
            'id', 'exam_id', 'identity_id', 'number', 'status', 'reopen_count', 'style', 'deadline', 'started_at', 'graded_at', 'score', 'passed',
        ).annotate(quiz_ends_at=F('exam__ends_at')).order_by('number'), to_attr='user_attempts'),
    )


def gateable(link, course=None):
    """Whether this link can require learners to wait for their session's end."""
    course = course or link.course
    return link.release == 'after_session' and course.delivery_mode == 'scheduled' and link.exam.audience == 'course'


def gated(link, course=None):
    if link.release in ('after_completion', 'required'):
        return link.exam.audience == 'course'
    return gateable(link, course) and not link.allow_before_session_end


def require_release(course, release):
    from rest_framework.exceptions import ValidationError

    from .i18n import translate
    if release == 'required' and course.delivery_mode != 'self_paced':
        raise ValidationError({'release': [translate('Only self-paced courses can require a passing exam.')]})
    if release == 'after_session' and course.delivery_mode != 'scheduled':
        raise ValidationError({'release': [translate('Only a course with scheduled sessions can open a quiz after the session.')]})


def requirement_history(exams):
    return exams.annotate(requirement_locked=(
        Exists(Attempt.objects.filter(exam_id=OuterRef('pk')))
        | Exists(Invitation.objects.filter(exam_id=OuterRef('pk')))
        | Exists(GeneralInvitation.objects.filter(exam_id=OuterRef('pk')))
    ))


def check_requirement_change(user, link, release):
    """A requirement belongs to a dedicated draft and cannot reinterpret prior attempts."""
    from rest_framework.exceptions import ValidationError

    from .i18n import translate
    if release is None or release == link.release or 'required' not in (link.release, release):
        return
    exam = link.exam
    if (not manages_exam(user, exam) or exam.published or exam.audience != 'course'
            or exam.assessment_links.exclude(pk=link.pk).exists()
            or requirement_history(Exam.objects.filter(pk=exam.pk)).get().requirement_locked):
        raise ValidationError(translate('To require a pass, use a draft for this course only, with no invitations or attempts.'))


def option(exam, user, course_id, membership):
    links = list(exam.assessment_links.all())
    now = timezone.now()
    starts = exam.starts_at if manages_exam(user, exam) else exam_opens_for(exam, user, membership)
    link = next((link for link in links if link.course_id == course_id), None)
    return {
        **({'requirement_locked': True} if link and not exam.published and manages_exam(user, exam)
           and getattr(exam, 'requirement_locked', False) else {}),
        'release': link.release if link else None,
        'allow_before_session_end': link.allow_before_session_end if link else True,
        'gateable': bool(link) and gateable(link),
        'gated': bool(link) and gated(link),
        'id': exam.pk, 'title': exam.title, 'style': exam.style, 'published': exam.published, 'audience': exam.audience,
        'available_to_me': exam.published and visible_exam(exam, user, membership),
        'question_count': exam.paper_size(),
        'other_courses': sum(link.course_id != course_id for link in links),
        'can_manage': manages_exam(user, exam),
        'starts_at': starts, 'ends_at': exam.ends_at,
        'window_state': 'upcoming' if starts and now < starts else 'closed' if exam.ends_at and now >= exam.ends_at else 'open',
    }


def course_assessments(course, context):
    from .serializers import ExamSerializer
    from .services import exam_audience_sets
    user = context['request'].user
    membership = context.setdefault('audience_sets', None)
    if membership is None:
        # Course payloads already refresh the learner's completion before prefetching.
        membership = context['audience_sets'] = exam_audience_sets(user, refresh_completion=False)
    from .access import manages_course
    manager = manages_course(user, course)
    rows = []
    exams = course.linked_assessments if hasattr(course, 'linked_assessments') else exam_queryset(user).filter(courses=course)
    from .course_sessions import released
    from .enrollments import user_enrollment
    serializer = ExamSerializer(context=context)
    pairs = [(next(link for link in exam.assessment_links.all() if link.course_id == course.pk), exam) for exam in exams]
    enrollment = user_enrollment(user, course) if any(link.release == 'required' for link, _ in pairs) else None
    for link, exam in sorted(pairs, key=lambda pair: (pair[0].created_at, pair[0].pk)):
        required = link.release == 'required'
        enrolled = required and enrollment and enrollment.status == 'approved' and released(course)
        if not manager and not (exam.published and (enrolled or visible_exam(exam, user, membership))):
            continue
        since = enrollment.completed_at if enrolled else None
        rows.append({**option(exam, user, course.pk, membership),
                     'active_attempt_id': serializer.get_active_attempt_id(exam),
                     'last_result': serializer.get_last_result(exam, since=since) if since or not required else None,
                     'has_passed': bool(since or not required) and serializer.get_has_passed(exam, since=since),
                     'attempts_remaining': serializer.get_attempts_remaining(exam),
                     'next_attempt_at': serializer.get_next_attempt_at(exam),
                     'next_round_at': serializer.get_next_round_at(exam),
                     'round_awaiting_grading': serializer.get_round_awaiting_grading(exam),
                     'attempts_used': serializer.get_attempts_used(exam),
                     'retry_interval_minutes': exam.retry_interval_minutes,
                     'server_time': serializer.get_server_time(exam)})
    return rows


def attach_quiz(user, course, exam, *, release=None, publish=False, allow_before_session_end=None):
    """Caller locks course then exam. Publication and linking share the transaction."""
    from rest_framework.exceptions import ValidationError

    from .i18n import translate
    from .services import audit
    require_release(course, release)
    if release == 'required' or exam.assessment_links.filter(release='required').exists():
        raise ValidationError(translate('This required exam must stay linked to its course.'))
    if publish:
        if exam.audience == 'invitation' or not exam.questions.exists() or (not exam.published and not manages_exam(user, exam)):
            raise ValidationError(translate('Choose a published quiz or your own draft with questions.'))
        if not exam.published:
            if exam.audience == 'all':
                exam.audience = 'course'
            exam.published = True
            exam.save(update_fields=['published', 'audience'])
            audit(user, 'exam.updated', exam.pk, {'published': True})
    elif exam.audience == 'invitation' and not manages_exam(user, exam):
        raise ValidationError(translate('Only the exam owner or an exam administrator can attach an invitation-only quiz.'))
    link, created = CourseAssessment.objects.get_or_create(course=course, exam=exam,
        defaults={'created_by': user, 'release': release or 'immediate',
                  'allow_before_session_end': True if allow_before_session_end is None else allow_before_session_end})
    changed = []
    for field, value in [('release', release), ('allow_before_session_end', allow_before_session_end)]:
        if value is not None and getattr(link, field) != value:
            setattr(link, field, value)
            changed.append(field)
    if changed:
        link.save(update_fields=changed)
        audit(user, 'course.assessment_release', course.pk,
              {'exam': exam.pk, 'release': link.release, 'allow_before_session_end': link.allow_before_session_end})
    elif created:
        audit(user, 'course.assessment_linked', course.pk, {'exam': exam.pk})
    return link

"""Course admission policy. Existing seats and completed work survive policy edits."""
from datetime import timedelta
from hashlib import sha256

from django.db.models import Exists, OuterRef, Q
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from .access import manages_course
from .i18n import translate
from .models import Attempt, Course, CourseAssessment, Enrollment, LearningAssignment

REASONS = {
    'early': 'Course registration has not opened yet.',
    'closed': 'Course registration has closed.',
    'prerequisite': 'Complete the prerequisite course before registering.',
    'passes': 'Pass all published exams in the prerequisite course before registering.',
}


def visible_courses(user):
    """Assignments allow discovery. They never remove the admission requirements."""
    assigned = LearningAssignment.objects.filter(user=user, cancelled_at=None, course_id=OuterRef('pk'))
    enrolled = Enrollment.objects.filter(user=user, course_id=OuterRef('pk'))
    return Q(hidden=False) | Exists(assigned) | Exists(enrolled)


def remember_link(request, course):
    # A registration may cross the sign-in redirect. Keep only a digest in
    # the server-side session and bound the number and lifetime of grants.
    now = timezone.now().timestamp()
    grants = {pk: grant for pk, grant in request.session.get('course_grants', {}).items()
              if grant[0] > now and pk != str(course.pk)}
    grants[str(course.pk)] = [now + timedelta(minutes=30).total_seconds(),
                              sha256(course.registration_key.encode()).hexdigest()]
    request.session['course_grants'] = dict(list(grants.items())[-8:])


def has_link(request, course):
    grant = request.session.get('course_grants', {}).get(str(course.pk))
    return bool(grant and course.registration_key and grant[0] > timezone.now().timestamp()
                and grant[1] == sha256(course.registration_key.encode()).hexdigest())


def completion_evidence(user_ids, course_id=None):
    """Map completed (user, course) pairs to whether every published exam was passed."""
    completed = Enrollment.objects.filter(user_id__in=user_ids, status='approved', completed_at__isnull=False,
                                          progress_known=True, progress=100).exclude(attendance='absent')
    if course_id:
        completed = completed.filter(course_id=course_id)
    passed = Attempt.objects.filter(identity__user_id=OuterRef(OuterRef('user_id')),
                                    exam_id=OuterRef('exam_id'), status='graded', passed=True)
    exams = CourseAssessment.objects.filter(course_id=OuterRef('course_id'), exam__published=True)
    # A mandatory course is a prerequisite only once each required paper
    # has been passed in a sitting started after this enrollment's lesson.
    post_lesson = passed.filter(started_at__gte=OuterRef(OuterRef('completed_at')))
    completed = completed.filter(~Exists(exams.filter(~Exists(post_lesson), release='required')))
    rows = completed.annotate(passed_all=Exists(exams) & ~Exists(exams.filter(~Exists(passed))))
    return {(user, course): ok for user, course, ok in rows.values_list('user_id', 'course_id', 'passed_all')}


def missing_requirement(course, user, evidence=None):
    if not course.prerequisite_id:
        return None
    if evidence is None:
        evidence = completion_evidence([user.pk], course.prerequisite_id)
    passed = evidence.get((user.pk, course.prerequisite_id))
    if passed is None:
        return 'prerequisite'
    return 'passes' if course.require_exam_pass and not passed else None


def window_block(course, now):
    if course.enrollment_opens_at and now < course.enrollment_opens_at:
        return 'early'
    if course.enrollment_closes_at and now >= course.enrollment_closes_at:
        return 'closed'
    return None


def lock_policy_edit(request, target=None):
    """Serialize graph edge additions before locking either endpoint.

    The first course row is the common lock on PostgreSQL. Ordinary enrollment,
    release and title writes never need it. SQLite serializes writers itself.
    """
    from .access import has_courses
    if not has_courses(request.user) or not isinstance(request.data, dict):
        return
    prior = request.data.get('prerequisite')
    if prior is None:
        return
    if isinstance(prior, bool) or not isinstance(prior, (str, int)) or not str(prior).isascii() or not str(prior).isdigit() or len(str(prior)) > 18:
        raise ValidationError(translate('Select an available prerequisite course.'))
    locked = Course.objects.select_for_update().order_by('pk').values_list('pk', flat=True)
    locked.first()
    list(locked.filter(pk__in=([int(prior), target] if target else [int(prior)])))


def validate_policy(course, data, user):
    def value(key):
        return data.get(key, getattr(course, key, None))

    opens, closes = value('enrollment_opens_at'), value('enrollment_closes_at')
    if opens and closes and opens >= closes:
        raise ValidationError(translate('Course registration must open before it closes.'))
    if 'prerequisite' not in data and 'require_exam_pass' not in data:
        return
    prior = value('prerequisite')
    if not prior:
        if value('require_exam_pass'):
            raise ValidationError(translate('Select a prerequisite course first.'))
        return
    if not course or prior.pk != course.prerequisite_id:
        from .course_sessions import released
        if not manages_course(user, prior) and (prior.hidden or not released(prior)):
            raise ValidationError(translate('Select an available prerequisite course.'))
    # The caller holds the dependency edit lock. Read edges once, even for a long chain.
    if course and prior.pk != course.prerequisite_id:
        edges = dict(Course.objects.filter(prerequisite__isnull=False).values_list('pk', 'prerequisite_id'))
        seen = {course.pk}
        key = prior.pk
        while key:
            if key in seen:
                raise ValidationError(translate('A course cannot require itself, even through another course.'))
            seen.add(key)
            key = edges.get(key)

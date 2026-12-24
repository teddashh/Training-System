"""Corporate training levels and explicitly scoped learning relationships."""
from django.db import IntegrityError, transaction
from django.db.models import Count, F, Q
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.views.decorators.cache import never_cache
from rest_framework import serializers
from rest_framework.decorators import api_view, permission_classes
from rest_framework.exceptions import (
    MethodNotAllowed,
    PermissionDenied,
    ValidationError,
)
from rest_framework.response import Response

from .access import AdminOnly, has_courses, scope, system_admin
from .attendance import complete_ended_sessions
from .course_grades import grade, qualifications
from .course_sessions import released
from .directory_pages import directory_page
from .i18n import translate
from .models import (
    Attempt,
    CourseAssessment,
    CourseSession,
    Enrollment,
    Exam,
    LearningAssignment,
    LearningProfile,
    TrainingCohort,
    TrainingLevel,
    User,
)
from .services import audit, exam_audience_sets, visible_exam


def person(user):
    if not user:
        return None
    return {'id': user.id, 'name': user.display_name or user.username, 'department': user.department,
            'job_title': user.job_title, 'active': user.is_active}


def level_data(row):
    return {'id': row.pk, 'revision': row.revision, 'name': row.name, 'position': row.position} if row else None


def cohort_data(row, *, members=False):
    result = {'id': row.pk, 'revision': row.revision, 'name': row.name, 'level': level_data(row.level),
              'supervisor': person(row.supervisor), 'capacity': row.capacity}
    if members:
        result['members'] = [person(user) for user in row.members.order_by('display_name', 'pk')]
        result['size'] = len(result['members'])
    else:
        result['size'] = row.size
    return result


def checked(form):
    data = form.initial_data
    if not isinstance(data, dict) or set(data) - set(form.fields):
        raise ValidationError(translate('Check the required fields.'))
    form.is_valid(raise_exception=True)
    return form.validated_data


def stale():
    return Response({'detail': translate('This record changed. Close it and reopen it before saving.')}, status=409)


class Revision(serializers.Serializer):
    revision = serializers.IntegerField(min_value=0, max_value=2147483647)


class LevelInput(serializers.Serializer):
    name = serializers.CharField(max_length=100)
    position = serializers.IntegerField(min_value=1, max_value=10000)


class Identifier(serializers.PrimaryKeyRelatedField):
    def __init__(self, **kwargs):
        super().__init__(pk_field=serializers.IntegerField(min_value=1, max_value=2147483647), **kwargs)


class CohortInput(serializers.Serializer):
    name = serializers.CharField(max_length=100)
    capacity = serializers.IntegerField(min_value=1, max_value=10000)
    level = Identifier(queryset=TrainingLevel.objects.all())
    supervisor = Identifier(queryset=User.objects.filter(is_active=True), allow_null=True)
    members = serializers.ListField(child=serializers.IntegerField(min_value=1, max_value=2147483647), max_length=10000)

    def validate(self, attrs):
        members = attrs['members']
        if len(members) > attrs['capacity']:
            raise ValidationError(translate('Increase capacity or remove people before saving.'))
        if (len(set(members)) != len(members) or attrs['supervisor'] and attrs['supervisor'].pk in members
                or User.objects.filter(pk__in=members, is_active=True).count() != len(members)):
            raise ValidationError(translate('Choose distinct active members and a separate supervisor.'))
        return attrs


@never_cache
@api_view(['GET'])
@permission_classes([AdminOnly])
def structure(request):
    cohorts = TrainingCohort.objects.select_related('level', 'supervisor').annotate(size=Count('members'))
    return Response({'levels': [level_data(row) for row in TrainingLevel.objects.all()],
                     'cohorts': [cohort_data(row) for row in cohorts.order_by('level__position', 'name')]})


@never_cache
@api_view(['GET', 'POST', 'PUT', 'DELETE'])
@permission_classes([AdminOnly])
def structure_item(request, kind, pk=None):
    cohort = kind == 'cohort'
    model = TrainingCohort if cohort else TrainingLevel
    if (request.method == 'POST') != (pk is None):
        raise MethodNotAllowed(request.method)
    if request.method == 'GET':
        row = get_object_or_404(model, pk=pk)
        return Response(cohort_data(row, members=True) if cohort else level_data(row))
    data = request.data.copy() if isinstance(request.data, dict) else {}
    revision = None
    if pk is not None:
        revision = checked(Revision(data={'revision': data.pop('revision', None)}))['revision']
    removing = request.method == 'DELETE'
    if removing and data:
        raise ValidationError(translate('Check the required fields.'))
    if not removing:
        form = CohortInput if cohort else LevelInput
        values = checked(form(data=data))
        members = values.pop('members', [])
    try:
        with transaction.atomic():
            row = get_object_or_404(model.objects.select_for_update(), pk=pk) if pk is not None else model()
            if revision is not None and revision != row.revision:
                return stale()
            if removing:
                row.delete()
                audit(request.user, f'{kind}.deleted', pk)
                return Response({'ok': True})
            for key, value in values.items():
                setattr(row, key, value)
            if pk is not None:
                row.revision += 1
            row.save()
            if cohort:
                row.members.set(members)
            audit(request.user, f'{kind}.saved', row.pk, {'revision': row.revision, 'members': len(members)})
            return Response(cohort_data(row, members=True) if cohort else level_data(row), status=200 if pk else 201)
    except IntegrityError:
        if removing:
            return Response({'detail': translate('Reassign everyone and all cohorts before deleting this level.')}, status=409)
        raise ValidationError(translate('Use a unique name and level number.')) from None


def reports(viewer):
    # A relationship is never inherited through another supervisor, group or department.
    if not viewer.is_active or getattr(viewer, 'learner_view', False):
        return User.objects.none()
    return User.objects.filter(
        Q(learning_profile__supervisor=viewer) | Q(training_cohorts__supervisor=viewer),
        is_active=True,
    ).exclude(pk=viewer.pk).distinct()


@never_cache
@api_view(['GET'])
def team(request):
    users = reports(request.user)
    query = request.query_params.get('search', '').strip()
    if query:
        users = users.filter(Q(display_name__icontains=query) | Q(department__icontains=query)
                             | Q(display_name='', username__icontains=query))
    rows, pagination = directory_page(users.order_by('display_name', 'pk'), request.query_params, 25)
    return Response({**pagination, 'results': [person(row) for row in rows]})


class ProfileInput(Revision):
    supervisor = Identifier(queryset=User.objects.filter(is_active=True),
                                                     required=False, allow_null=True)
    level = Identifier(queryset=TrainingLevel.objects.all(), required=False, allow_null=True)
    bio = serializers.CharField(required=False, allow_blank=True, max_length=1000)
    goals = serializers.CharField(required=False, allow_blank=True, max_length=1000)
    expertise = serializers.CharField(required=False, allow_blank=True, max_length=500)
    office_hours = serializers.CharField(required=False, allow_blank=True, max_length=300)


def profile_data(user, profile, *, supervisor=None):
    cohorts = user.training_cohorts.select_related('level', 'supervisor')
    if supervisor:
        cohorts = cohorts.filter(supervisor=supervisor)
    direct = profile.supervisor if not supervisor or profile.supervisor_id == supervisor.pk else None
    return {'person': person(user), 'revision': profile.revision, 'supervisor': person(direct),
            'level': level_data(profile.level), 'bio': profile.bio, 'goals': profile.goals,
            'office_hours': profile.office_hours, 'expertise': profile.expertise,
            'cohorts': [{'id': row.pk, 'name': row.name, 'level': level_data(row.level),
                         'supervisor': person(row.supervisor)} for row in cohorts]}


@never_cache
@api_view(['GET', 'PATCH'])
def learning_profile(request, pk):
    viewer = request.user
    admin = system_admin(viewer)
    own = viewer.pk == pk
    if request.method == 'GET':
        users = User.objects.all() if admin or own else reports(viewer)
        user = get_object_or_404(users.select_related('learning_profile__level', 'learning_profile__supervisor'), pk=pk)
        profile = getattr(user, 'learning_profile', None) or LearningProfile(user=user)
        return Response(profile_data(user, profile, supervisor=None if own or admin else viewer))
    if not admin and (not own or not isinstance(request.data, dict) or {'supervisor', 'level'} & set(request.data)):
        raise PermissionDenied()
    values = checked(ProfileInput(data=request.data))
    revision = values.pop('revision')
    if not values or getattr(values.get('supervisor'), 'pk', None) == pk:
        raise ValidationError(translate('Check the required fields.'))
    with transaction.atomic():
        if values.get('level'):
            get_object_or_404(TrainingLevel.objects.select_for_update(), pk=values['level'].pk)
        # Lock the owner even on the first edit when no profile row exists yet.
        user = get_object_or_404(User.objects.select_for_update(no_key=True), pk=pk)
        profile = LearningProfile.objects.filter(user=user).first() or LearningProfile(user=user)
        if revision != profile.revision:
            return stale()
        for key, value in values.items():
            setattr(profile, key, value)
        profile.revision += 1
        profile.save()
        audit(viewer, 'learning_profile.saved', pk, {'revision': profile.revision, 'fields': sorted(values)})
        return Response(profile_data(user, profile))


def session_event(kind, course, session):
    return {'kind': kind, 'title': course.title, 'detail': session.title, 'starts_at': session.starts_at,
            'ends_at': session.ends_at, 'time_zone': session.time_zone}


def course_record(row, attached, visible, scores, *, own):
    progress = row.progress if row.progress_known else None
    policy = row.course.grade_policy
    if not policy.get('visible') or any(
        (row.course_id, item['id']) not in attached or item['id'] not in visible for item in policy.get('exams', [])
    ):
        policy = None
    score, label = grade(policy, progress, scores)
    result = {'id': row.course_id, 'title': row.course.title, 'progress': progress,
              'attendance': row.attendance, 'completed_at': row.completed_at, 'score': score, 'grade': label}
    if own:
        owner = row.course.owner
        if has_courses(owner):
            profile = getattr(owner, 'learning_profile', None) or LearningProfile(user=owner)
            result['instructor'] = {'name': owner.display_name or owner.username, 'bio': profile.bio,
                                    'office_hours': profile.office_hours, 'expertise': profile.expertise}
    return result


@never_cache
@api_view(['GET'])
def records(request, pk):
    """Read-only evidence. A supervisor receives no sitting identifiers, answers or launch links."""
    own = pk == request.user.pk
    admin = system_admin(request.user)
    user = get_object_or_404(User.objects if own or admin else reports(request.user), pk=pk)
    now = timezone.now()
    seats = Enrollment.objects.filter(
        Q(course__release_at=None) | Q(course__release_at__lte=now),
        user=user, status='approved', course__published=True,
    )
    # The first visit after a session ends must use the same credit for progress and exam access.
    complete_ended_sessions(seats.filter(session__course_id=F('course_id')), now)
    rows = list(seats.select_related('session', 'course__owner__learning_profile')
                .defer('course__blocks').order_by('course__title', 'pk'))
    links = CourseAssessment.objects.filter(course_id__in=[row.course_id for row in rows]).values_list(
        'course_id', 'exam_id', 'release', 'exam__published')
    attached = {(course, exam) for course, exam, _, _ in links}
    evidence = qualifications(rows, {exam: course for course, exam, release, live in links if live and release == 'required'})
    attempts = list(Attempt.objects.filter(identity__user=user, status='graded', score__range=(0, 100)).values(
        'exam_id', 'number', 'score', 'passed', 'submitted_at', 'graded_at').order_by('-started_at', '-pk'))
    audience = exam_audience_sets(user, refresh_completion=False)
    candidates = ({entry['exam_id'] for entry in attempts} | {exam for _, exam in attached}
                  | audience['assignments'] | audience['people'])
    visible = {exam.pk: exam for exam in Exam.objects.filter(pk__in=candidates, published=True)
               if visible_exam(exam, user, audience)}
    best, exams, calendar = {}, [], []
    for entry in attempts:
        exam = visible.get(entry['exam_id'])
        if exam:
            best[exam.pk] = max(best.get(exam.pk, 0), entry['score'])
            exams.append({**entry, 'title': exam.title})
    courses = []
    for row in rows:
        record = course_record(row, attached, visible, best, own=own)
        if status := evidence.get((user.pk, row.course_id)):
            record['qualification'] = status[0]
        courses.append(record)
        if (row.session and row.course.delivery_mode == 'scheduled' and not row.session.cancelled
                and row.session.course_id == row.course_id):
            calendar.append(session_event('session', row.course, row.session))
    if (own and has_courses(request.user)) or (admin and has_courses(user)):
        duties = Q(course__owner=user)
        if scope(request.user if own else user, 'courses') == 'own':
            duties |= Q(course__teaching_team__user=user)
        teaching = (CourseSession.objects.filter(duties, course__delivery_mode='scheduled',
                                                course__published=True, cancelled=False)
                    .select_related('course').defer('course__blocks').distinct())
        calendar.extend(session_event('teaching', item.course, item) for item in teaching if released(item.course, now))
    for exam in visible.values():
        if exam.starts_at or exam.ends_at:
            calendar.append({'kind': 'exam', 'title': exam.title, 'starts_at': exam.starts_at or exam.ends_at,
                             'ends_at': exam.ends_at if exam.starts_at else None})
    deadlines = LearningAssignment.objects.filter(user=user, cancelled_at=None, due_at__isnull=False).select_related('course')
    for item in deadlines:
        target = item.course if item.course and released(item.course, now) else visible.get(item.exam_id)
        if target:
            calendar.append({'kind': 'due', 'title': target.title, 'starts_at': item.due_at, 'ends_at': None})
    calendar.sort(key=lambda event: (event['starts_at'], event['kind'], event['title']))
    return Response({'person': person(user), 'courses': courses, 'exams': exams, 'calendar': calendar})

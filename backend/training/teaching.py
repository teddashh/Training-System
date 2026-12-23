"""Per-course teaching duties do not extend authoring, directory or reporting scopes."""

from django.db import transaction
from django.db.models import Count, Prefetch, Q
from django.shortcuts import get_object_or_404
from rest_framework import serializers
from rest_framework.exceptions import APIException, PermissionDenied, ValidationError

from .access import eligible_teachers, manages_course, may_edit_teaching_plan, scope
from .course_sessions import session_data
from .directory_pages import directory_page
from .i18n import translate
from .models import Course, CourseSession, CourseSubject, TeachingAssignment
from .people import filter_audience_people
from .services import audit


class TeamConflict(APIException):
    status_code = 409


def can_take_attendance(user, course):
    return (course.delivery_mode == 'scheduled' and scope(user, 'courses') == 'own'
            and course.teaching_team.filter(user=user).exists())


def managed_course(user, course_id):
    course = get_object_or_404(Course, pk=course_id)
    if not manages_course(user, course):
        raise PermissionDenied()
    return course


def candidates(user, course_id, params):
    course = managed_course(user, course_id)
    people = filter_audience_people(eligible_teachers(course), params, user).order_by('display_name', 'username', 'pk')
    rows, meta = directory_page(people, params, default_size=10)
    return {**meta, 'results': list(rows.values('id', 'display_name', 'username', 'department'))}


def subject_data(subject):
    return {'id': subject.pk, 'title': subject.title, 'plan': subject.plan}


def assignments(user):
    if scope(user, 'courses') == 'none':
        raise PermissionDenied()
    if scope(user, 'courses') != 'own':
        return []
    sessions = CourseSession.objects.annotate(reserved_count=Count(
        'enrollments', filter=Q(enrollments__status__in=['approved', 'pending'])))
    rows = user.teaching_assignments.select_related('course').prefetch_related(
        'subjects', Prefetch('course__sessions', queryset=sessions)).order_by('course__title', 'pk')
    return [{
        'id': row.course_id, 'title': row.course.title, 'role': row.role, 'revision': row.course.teaching_revision,
        'subjects': [subject_data(s) for s in row.subjects.all() if s.course_id == row.course_id],
        'sessions': [{**session_data(s), 'meeting_url': s.meeting_url} for s in row.course.sessions.all()
                     if not s.cancelled and row.course.delivery_mode == 'scheduled'],
    } for row in rows]


def team(course):
    teachers = course.teaching_team.select_related('user').prefetch_related('subjects').order_by('id')
    return {'revision': course.teaching_revision, 'subjects': [subject_data(s) for s in course.subjects.all()],
            'members': [
                {'user': row.user_id, 'name': row.user.display_name or row.user.username, 'role': row.role,
                 'active': scope(row.user, 'courses') == 'own',
                 'subjects': [s.pk for s in row.subjects.all() if s.course_id == course.pk]}
                for row in teachers]}


class TeamChange(serializers.Serializer):
    action = serializers.ChoiceField(choices=['assign', 'remove', 'subject', 'delete_subject', 'plan'])
    revision = serializers.IntegerField(min_value=0)
    user = serializers.IntegerField(min_value=1, required=False)
    role = serializers.ChoiceField(choices=['instructor', 'assistant'], required=False)
    subjects = serializers.ListField(child=serializers.IntegerField(min_value=1), max_length=100, default=list)
    subject = serializers.IntegerField(min_value=1, required=False)
    title = serializers.CharField(max_length=100, required=False)
    plan = serializers.CharField(max_length=5000, allow_blank=True, required=False)

    def validate(self, data):
        required = {'assign': ['user', 'role'], 'remove': ['user'], 'subject': ['title'],
                    'delete_subject': ['subject'], 'plan': ['subject', 'plan']}
        if any(key not in data for key in required[data['action']]):
            raise ValidationError(translate('Check the required fields.'))
        return data


@transaction.atomic
def change_team(user, course_id, data):
    # Serialize membership edits, plan edits and attendance marks on the same course.
    course = get_object_or_404(Course.objects.select_for_update(), pk=course_id)
    manager = manages_course(user, course)
    if not manager and (not isinstance(data, dict) or data.get('action') != 'plan'
                        or scope(user, 'courses') != 'own'):
        raise PermissionDenied()
    form = TeamChange(data=data)
    form.is_valid(raise_exception=True)
    values = form.validated_data
    action = values['action']
    if not manager and not may_edit_teaching_plan(user, course, values['subject']):
        raise PermissionDenied()
    if values['revision'] != course.teaching_revision:
        raise TeamConflict(translate('The teaching team changed. Reload to see the latest assignments.'))
    details = {}
    if action == 'assign':
        ids = set(values['subjects'])
        if (not eligible_teachers(course).filter(pk=values['user']).exists()
                or course.subjects.filter(pk__in=ids).count() != len(ids)):
            raise ValidationError(translate('Choose an eligible instructor and subjects from this course.'))
        member, _ = TeachingAssignment.objects.update_or_create(
            course=course, user_id=values['user'], defaults={'role': values['role']})
        member.subjects.set(ids)
        details = {'user': member.user_id, 'role': member.role, 'subjects': sorted(ids)}
    elif action == 'remove':
        get_object_or_404(course.teaching_team, user_id=values['user']).delete()
        details = {'user': values['user']}
    else:
        subject = (get_object_or_404(course.subjects, pk=values['subject']) if 'subject' in values
                   else CourseSubject(course=course))
        if action == 'delete_subject':
            if subject.assignments.exists():
                raise ValidationError(translate('Remove teaching assignments from this subject before deleting it.'))
            details = {'subject': subject.pk}
            subject.delete()
        else:
            if action == 'subject':
                subject.title = ' '.join(values['title'].split())
                subject.title_key = subject.title.casefold()
                if course.subjects.filter(title_key=subject.title_key).exclude(pk=subject.pk).exists():
                    raise ValidationError(translate('This subject already exists in the course.'))
            if 'plan' in values:
                subject.plan = values['plan']
            subject.save()
            details = {'subject': subject.pk}
    course.teaching_revision += 1
    course.save(update_fields=['teaching_revision'])
    audit(user, f'course.teaching_{action}', course.pk, details)
    return team(course) if manager else {'revision': course.teaching_revision}

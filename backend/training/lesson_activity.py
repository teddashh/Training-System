"""Lesson evidence is separate from official exam scores. Video times are client observations."""

from django.db import transaction
from django.db.models import Count, Max, Sum
from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.response import Response

from .access import has_results, manages_course
from .course_grades import complete_modules
from .csv_exports import csv_bytes
from .directory_pages import directory_page
from .i18n import translate
from .lessons import Changed, require_reader, study_state
from .materials import check_availability
from .models import Course, CourseLesson, LessonStudy, LessonWatch


class Observation(serializers.Serializer):
    session = serializers.UUIDField()
    sequence = serializers.IntegerField(min_value=1, max_value=2_147_483_647)
    duration_ms = serializers.IntegerField(min_value=1, max_value=86_400_000)
    position_ms = serializers.IntegerField(min_value=0)
    watched_ms = serializers.IntegerField(min_value=0)

    def validate(self, data):
        if max(data['position_ms'], data['watched_ms']) > data['duration_ms']:
            raise ValidationError(translate('Invalid playback position.'))
        return data


def observe(study, raw):
    form = Observation(data=raw)
    form.is_valid(raise_exception=True)
    data = form.validated_data
    watch = study.watches.filter(session=data['session']).first()
    if watch:
        if data['sequence'] <= watch.sequence:
            return
        if watch.duration_ms != data['duration_ms'] or watch.watched_ms > data['watched_ms']:
            raise ValidationError(translate('Invalid playback position.'))
        for field, value in data.items():
            setattr(watch, field, value)
        watch.save()
    else:
        study.watches.create(**data)
    study.position_ms = data['position_ms']
    if data['watched_ms'] and study.position_ms >= data['duration_ms'] - min(500, data['duration_ms'] // 10):
        study.finished_video = True
    study.save(update_fields=['position_ms', 'finished_video'])


class Answer(serializers.Serializer):
    at = serializers.IntegerField(min_value=0)
    attempt = serializers.IntegerField(min_value=1)
    option = serializers.IntegerField(min_value=0)


def answer(study, questions, raw):
    form = Answer(data=raw)
    form.is_valid(raise_exception=True)
    data = form.validated_data
    key = str(data['at'])
    marker = questions.get(key)
    if not marker or data['option'] >= len(marker['choices']):
        raise ValidationError(translate('Choose an answer from this checkpoint.'))
    previous = study.answers.get(key, {'attempts': 0, 'correct': False})
    if previous['correct'] or data['attempt'] <= previous['attempts']:
        return
    if data['attempt'] != previous['attempts'] + 1:
        raise Changed()
    study.answers[key] = {'attempts': data['attempt'], 'correct': data['option'] == marker['answer']}
    study.save(update_fields=['answers'])


@transaction.atomic
def activity(request, course_id, lesson_id):
    data = request.data
    if not isinstance(data, dict) or data.get('kind') not in ('answer', 'watch', 'complete'):
        raise ValidationError(translate('Check the required fields.'))
    # Only completion changes enrollment progress. Heartbeats for different learners
    # serialize on their own study, never on a shared course or session row.
    completing = data['kind'] == 'complete'
    course = get_object_or_404(Course.objects.select_for_update() if completing else Course.objects, pk=course_id)
    user = request.user
    require_reader(course, user)
    if course.packages.exists():
        raise PermissionDenied()
    lesson = get_object_or_404(course.lessons.select_related('video'), pk=lesson_id, published=True)
    if data.get('revision') != lesson.revision:
        raise Changed()
    if lesson.video_id:
        check_availability(lesson.video, user=user)
    elif not completing:
        raise ValidationError(translate('Select a video and use one chapter per timestamp.'))
    study, _ = LessonStudy.objects.select_for_update().get_or_create(
        user=user, lesson=lesson, edition=lesson.edition)
    questions = {str(m['at']): m for m in lesson.markers if 'answer' in m}
    result = {}
    if data['kind'] == 'watch':
        observe(study, data)
    elif data['kind'] == 'answer':
        answer(study, questions, data)
    else:
        if (lesson.video_id and not study.finished_video
                or any(not study.answers.get(key, {}).get('correct') for key in questions)):
            raise ValidationError(translate('Finish the video and answer each checkpoint correctly.'))
        if not study.completed_at:
            study.completed_at = timezone.now()
            study.save(update_fields=['completed_at'])
        result = complete_modules(course, user, {}, lesson=lesson)
    return Response({**study_state(study), **result})


def statistics(request, course_id, lesson_id):
    lesson = get_object_or_404(CourseLesson.objects.select_related('course'), pk=lesson_id, course_id=course_id)
    if not manages_course(request.user, lesson.course) or not has_results(request.user):
        raise PermissionDenied()
    params = request.query_params
    enrolled = lesson.course.enrollments.filter(status='approved').values('user_id')
    studies = lesson.studies.filter(edition=lesson.edition, user_id__in=enrolled)
    private = {'Cache-Control': 'private, no-store'}
    if 'learner' in params:
        if not params['learner'].isascii() or not params['learner'].isdecimal() or len(params['learner']) > 10:
            raise ValidationError(translate('Check the required fields.'))
        watches = LessonWatch.objects.filter(study__in=studies.filter(user_id=int(params['learner']))).order_by('-updated_at', '-id')
        page, meta = directory_page(watches, params, default_size=20)
        return Response({**meta, 'results': list(page.values('started_at', 'updated_at', 'duration_ms',
                                                             'position_ms', 'watched_ms'))}, headers=private)
    rows = studies.select_related('user').annotate(
        sessions=Count('watches'), watched_ms=Sum('watches__watched_ms', default=0), last_seen=Max('watches__updated_at'),
    ).order_by('user__display_name', 'user__username', 'pk')
    if params.get('csv') == '1':
        keys = [str(m['at']) for m in lesson.markers if 'answer' in m]
        columns = ['person', 'sessions', 'watched_ms', 'last_seen', 'completed_at',
                   *[f'checkpoint_{key}s_{field}' for key in keys for field in ('attempts', 'correct')]]
        values = ([row.user.display_name or row.user.username, row.sessions, row.watched_ms, row.last_seen,
                   row.completed_at, *[row.answers.get(key, {}).get(field, '') for key in keys
                                       for field in ('attempts', 'correct')]] for row in rows.iterator())
        response = HttpResponse(csv_bytes(columns, values), content_type='text/csv; charset=utf-8', headers=private)
        response['Content-Disposition'] = f'attachment; filename="lesson-{lesson.pk}-activity.csv"'
        return response
    page, meta = directory_page(rows, params, default_size=20)
    return Response({**meta, 'results': [
        {'user': row.user_id, 'person': row.user.display_name or row.user.username,
         'sessions': row.sessions, 'watched_ms': row.watched_ms, 'last_seen': row.last_seen,
         'completed_at': row.completed_at, 'answers': row.answers} for row in page]}, headers=private)

"""Native lesson outlines. Existing release, material and assessment rules still apply."""

from django.db import transaction
from django.shortcuts import get_object_or_404
from rest_framework import serializers
from rest_framework.exceptions import APIException, PermissionDenied, ValidationError
from rest_framework.response import Response

from .access import has_results, manages_course
from .course_grades import native_modules
from .enrollments import check_learning_access
from .i18n import translate
from .material_timing import lessons_state
from .materials import is_video, material_rows
from .models import Course, CourseLesson, LessonStudy
from .services import audit, exam_audience_sets, visible_exam


class Changed(APIException):
    status_code = 409

    def __init__(self):
        super().__init__(translate('The lesson changed. Reload before saving.'))


class Marker(serializers.Serializer):
    at = serializers.IntegerField(min_value=0, max_value=86400)
    title = serializers.CharField(max_length=160)
    question = serializers.CharField(max_length=1000, required=False)
    choices = serializers.ListField(child=serializers.CharField(max_length=300), min_length=2, max_length=8, required=False)
    answer = serializers.IntegerField(min_value=0, required=False)

    def validate(self, data):
        choices = data.get('choices', [])
        if {'question', 'choices', 'answer'} & data.keys() and (
            'question' not in data or data.get('answer', len(choices)) >= len(choices)
            or len({c.casefold() for c in choices}) != len(choices)
        ):
            raise ValidationError(translate('Use distinct choices and select one correct answer.'))
        return data


class LessonInput(serializers.Serializer):
    id = serializers.IntegerField(min_value=1, required=False)
    revision = serializers.IntegerField(min_value=1, required=False)
    module = serializers.CharField(max_length=100)
    title = serializers.CharField(max_length=200)
    body = serializers.CharField(max_length=20000, allow_blank=True, default='')
    published = serializers.BooleanField(default=False)
    section = serializers.CharField(max_length=24, allow_blank=True, default='')
    video = serializers.IntegerField(source='video_id', min_value=1, allow_null=True, default=None)
    resources = serializers.ListField(child=serializers.IntegerField(min_value=1), max_length=50, default=list)
    exam = serializers.IntegerField(source='exam_id', min_value=1, allow_null=True, default=None)
    markers = Marker(many=True, max_length=100, default=list)

    def validate(self, data):
        course = self.context['course']
        video = data['video_id']
        resources = set(data['resources'])
        materials = course.materials.in_bulk(resources | ({video} if video else set()))
        exams = {data['exam_id']} if data['exam_id'] and course.assessment_links.filter(
            exam_id=data['exam_id']).exists() else set()
        sections = {m['id'] for m in native_modules(course.blocks)} if data['section'] else set()
        return validate_references(data, materials, exams, sections)


def validate_references(data, materials, exams, sections):
    """Also validate archive slots during preview without creating temporary courses."""
    video = data['video_id']
    resources = set(data['resources'])
    if (len(data['resources']) != len(resources) or resources - materials.keys()
            or any(is_video(materials[pk]) for pk in resources)
            or video and (video not in materials or not is_video(materials[video]))
            or data['exam_id'] and data['exam_id'] not in exams
            or data['section'] and data['section'] not in sections):
        raise ValidationError(translate('Choose sections, materials and assessments from this course.'))
    markers = data['markers']
    markers.sort(key=lambda m: m['at'])
    if len({m['at'] for m in markers}) != len(markers) or (markers and not video):
        raise ValidationError(translate('Select a video and use one chapter per timestamp.'))
    if data['published'] and not any(data[k] for k in ('body', 'section', 'resources', 'video_id', 'exam_id')):
        raise ValidationError(translate('Add content before publishing a lesson.'))
    return data


def require_reader(course, user):
    check_learning_access(user, course)
    if lessons_state(course, user) != 'open' or not course.enrollments.filter(user=user, status='approved').exists():
        raise PermissionDenied(translate('Lessons are not available now.'))


def study_state(study):
    return {'completed': bool(study and study.completed_at), 'answers': study.answers if study else {},
            'position_ms': study.position_ms if study else 0, 'finished_video': bool(study and study.finished_video)}


def outline(course, user, manager):
    rows = course.lessons.prefetch_related('resources')
    if not manager:
        rows = rows.filter(published=True)
    lessons = list(rows)
    studies = {} if manager else {(s.lesson_id, s.edition): s for s in LessonStudy.objects.filter(
        lesson__in=lessons, user=user)}
    exams = {row.exam_id for row in lessons if row.exam_id}
    if exams:
        membership = None if manager else exam_audience_sets(user, refresh_completion=False)
        exams = {e.id for e in course.assessments.filter(id__in=exams)
                 if manager or (e.published and visible_exam(e, user, membership))}
    materials = material_rows(course, user=user)
    ids = {item['id'] for item in materials}
    available = {item['id'] for item in materials if manager or item['available']}
    sections = native_modules(course.blocks)
    result = []
    for row in lessons:
        markers = row.markers if manager else [
            {key: value for key, value in marker.items() if key != 'answer'} for marker in row.markers]
        result.append({
            'id': row.pk, 'revision': row.revision, 'module': row.module, 'title': row.title,
            'body': row.body, 'published': row.published, 'section': row.section,
            'video': row.video_id if row.video_id in ids else None,
            'video_locked': bool(row.video_id and row.video_id not in available),
            'exam': row.exam_id if row.exam_id in exams else None,
            'resources': [m.pk for m in row.resources.all() if m.pk in ids],
            'markers': markers if row.video_id in available else [],
            **study_state(studies.get((row.pk, row.edition))),
        })
    return {'lessons': result, 'materials': materials, 'sections': sections, 'can_report': manager and has_results(user)}


def change(course, user, raw):
    if not isinstance(raw, dict):
        raise ValidationError(translate('Check the required fields.'))
    if 'order' in raw:
        rows = list(course.lessons.all())
        ids = [r.pk for r in rows]
        order = raw['order']
        if not isinstance(order, list) or any(type(pk) is not int for pk in order) or sorted(order) != sorted(ids):
            raise ValidationError(translate('Include every lesson exactly once.'))
        if raw.get('previous') != ids:
            raise Changed()
        positions = {pk: index for index, pk in enumerate(order)}
        for row in rows:
            row.position = positions[row.pk]
        CourseLesson.objects.bulk_update(rows, ['position'])
        audit(user, 'course.lesson_order', course.pk, {'count': len(rows)})
        return
    if 'delete' in raw:
        if type(raw['delete']) is not int:
            raise ValidationError(translate('Check the required fields.'))
        row = get_object_or_404(course.lessons, pk=raw['delete'])
        if raw.get('revision') != row.revision:
            raise Changed()
        if row.studies.exists():
            raise ValidationError(translate('This lesson has learner activity. Unpublish it instead.'))
        row.delete()
        audit(user, 'course.lesson_deleted', course.pk, {'lesson': raw['delete']})
        return
    form = LessonInput(data=raw, context={'course': course})
    form.is_valid(raise_exception=True)
    data = form.validated_data
    pk, revision = data.pop('id', None), data.pop('revision', None)
    resources = data.pop('resources')
    if pk:
        row = get_object_or_404(course.lessons, pk=pk)
        if revision != row.revision:
            raise Changed()
        row.revision += 1
        if (any(getattr(row, k) != data[k] for k in ('video_id', 'markers', 'section', 'body', 'exam_id'))
                or set(resources) != set(row.resources.values_list('id', flat=True))):
            row.edition += 1
        for key, value in data.items():
            setattr(row, key, value)
    else:
        if course.lessons.count() >= 100:
            raise ValidationError(translate('A course can have up to 100 lessons.'))
        last = course.lessons.last()
        row = CourseLesson(course=course, position=last.position + 1 if last else 0, **data)
    row.save()
    row.resources.set(resources)
    audit(user, 'course.lesson_saved', course.pk, {'lesson': row.pk, 'revision': row.revision, 'published': row.published})


@transaction.atomic
def lessons(request, course_id):
    write = request.method == 'POST'
    course = get_object_or_404(Course.objects.select_for_update() if write else Course.objects.all(), pk=course_id)
    manager = manages_course(request.user, course)
    if course.venue != 'online' or course.packages.exists() or write and not manager:
        raise PermissionDenied()
    if write:
        change(course, request.user, request.data)
    elif not manager:
        require_reader(course, request.user)
    return Response(outline(course, request.user, manager), headers={'Cache-Control': 'private, no-store'})

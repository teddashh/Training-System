"""Import editable lessons and linked exams without publishing or assigning them."""
import json
from functools import lru_cache
from pathlib import Path

from django.conf import settings
from django.db import transaction
from rest_framework import serializers
from rest_framework.decorators import api_view, permission_classes
from rest_framework.response import Response

from .email_views import EmailAdministrator
from .models import Course, CourseAssessment, Exam, Question
from .services import audit


class Selection(serializers.Serializer):
    required_training = serializers.BooleanField(default=False)
    country = serializers.ChoiceField(choices=('TW', 'US'))
    ids = serializers.ListField(child=serializers.SlugField(max_length=64), allow_empty=False, max_length=100)


@lru_cache(maxsize=2)
def catalogue(country):
    path = Path(settings.LOCALE_ROOT).parent / 'curriculum' / f'{country}.json'
    return json.loads(path.read_text(encoding='utf-8'))


@transaction.atomic
def install(country, items, owner, *, required_training=False):
    created = 0
    # Skip whole existing packs in one narrow read. A concurrent first import
    # is still resolved by get_or_create and the database uniqueness constraint.
    keys = [f"{country}/{item['id']}" for item in items]
    existing = set(Course.objects.filter(starter_key__in=keys).values_list('starter_key', flat=True))
    for item, key in zip(items, keys, strict=True):
        if key in existing:
            continue
        blocks = [
            block for lesson in item['lessons']
            for block in ({'type': 'heading', 'text': lesson['heading']}, {'type': 'text', 'text': lesson['body']})
        ]
        course, new = Course.objects.get_or_create(
            starter_key=key,
            defaults={'title': item['title'], 'description': item['summary'], 'owner': owner,
                      'category': '台灣職場' if country == 'TW' else 'US workplace',
                      'blocks': blocks, 'duration_minutes': 15},
        )
        if not new:
            continue
        exam = Exam.objects.create(
            owner=owner, audience='course', style='standard', duration_minutes=10, pass_score=80, shuffle_questions=True,
            title=course.title + ('測驗' if country == 'TW' else ' quiz'), shuffle_options=True,
        )
        Question.objects.bulk_create([
            Question(exam=exam, position=index, description=q['prompt'], options=q['choices'],
                     solution=[q['answer']], explanation=q['explanation'], points=20)
            for index, q in enumerate(item['questions'])
        ])
        CourseAssessment.objects.create(course=course, exam=exam, created_by=owner,
                                        release='required' if required_training else 'after_completion')
        audit(owner, 'exam.created', exam.pk, {'starter': course.starter_key})
        audit(owner, 'course.created', course.pk, {'starter': course.starter_key})
        created += 1
    return created


@api_view(['GET', 'POST'])
@permission_classes([EmailAdministrator])
def curriculum(request):
    writing = request.method == 'POST'
    selection = Selection(data=request.data if writing else request.query_params, partial=not writing)
    selection.is_valid(raise_exception=True)
    country = selection.validated_data.get('country')
    if not country:
        raise serializers.ValidationError({'country': 'TW / US'})
    items = catalogue(country)
    created = 0
    if writing:
        ids = selection.validated_data['ids']
        requested = set(ids)
        # Canonical catalogue order also fixes the lock order for overlapping imports.
        chosen = [item for item in items if item['id'] in requested]
        if len(chosen) != len(ids):
            raise serializers.ValidationError({'ids': 'Invalid selection.'})
        created = install(country, chosen, request.user, required_training=selection.validated_data['required_training'])
    # Read current links, including renamed drafts and courses whose exam was removed.
    rows = Course.objects.filter(starter_key__startswith=f'{country}/').order_by(
        'id', 'assessment_links__id',
    ).values_list('starter_key', 'id', 'title', 'published', 'assessment_links__exam_id',
                  'assessment_links__exam__title', 'assessment_links__exam__published')
    records = {}
    for key, pk, title, published, exam, name, live in rows:
        record = records.setdefault(key.split('/', 1)[1], {
            'id': pk, 'title': title, 'published': published, 'exams': [],
        })
        if exam is not None:
            record['exams'].append({'id': exam, 'title': name, 'published': live})
    return Response({'items': items, 'installed': list(records), 'records': records, 'created': created},
                    headers={'Cache-Control': 'no-store'})

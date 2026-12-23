"""Course-scoped session review. Never return the unfiltered runtime buffer."""
import re

from django.db import transaction
from django.db.models import OuterRef, Subquery
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import serializers
from rest_framework.decorators import api_view
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response

from .access import manages, manages_course
from .enrollments import check_learning_access
from .models import Course, ScormPackage, ScormSession, ScormState
from .services import audit

PAGE_SIZE = 20
INTERACTION = re.compile(
    r'cmi\.interactions\.(\d{1,4})\.(id|type|description|learner_response|student_response|result|latency)'
)


class Review(serializers.Serializer):
    session = serializers.IntegerField(min_value=1, max_value=2**63 - 1)
    feedback = serializers.CharField(max_length=4000, allow_blank=True)


class Filters(serializers.Serializer):
    before = serializers.IntegerField(min_value=1, max_value=2**63 - 1, required=False)
    search = serializers.CharField(max_length=100, required=False, allow_blank=True)


def _row(session, titles):
    cmi = session.results
    comments = {}
    if cmi.get('cmi.comments'):
        comments[-1] = cmi['cmi.comments']
    interactions = {}
    for key, value in cmi.items():
        comment = re.fullmatch(r'cmi\.comments_from_learner\.([0-9]{1,4})\.comment', key)
        if comment and value:
            comments[int(comment[1])] = value
        match = INTERACTION.fullmatch(key)
        if match:
            index, name = match.groups()
            field = 'response' if name in ('learner_response', 'student_response') else name
            interactions.setdefault(int(index), {})[field] = value
    return {
        'id': session.pk, 'learner': session.user.display_name or session.user.username,
        'activity': titles.get((session.package_id, session.activity), ''),
        'package': session.package.title, 'version': session.package.version,
        'started_at': session.started_at, 'saved_at': session.saved_at,
        'centiseconds': session.centiseconds, 'feedback': session.feedback or '',
        'status': cmi.get('cmi.core.lesson_status') if session.package.version == '1.2'
                  else cmi.get('cmi.completion_status'),
        'success': cmi.get('cmi.success_status'),
        'score': cmi.get('cmi.score.raw') or cmi.get('cmi.core.score.raw') or cmi.get('cmi.score.scaled'),
        'scaled': bool(cmi.get('cmi.score.scaled') and not cmi.get('cmi.score.raw')),
        'comments': [comments[i] for i in sorted(comments)],
        'interactions': [interactions[i] for i in sorted(interactions)],
    }


@api_view(['GET', 'POST'])
def sessions(request, course_id):
    course = get_object_or_404(Course, pk=course_id)
    mine = request.method == 'GET' and request.query_params.get('mine') == '1'
    rows = ScormSession.objects.filter(package__course=course)
    if mine:
        check_learning_access(request.user, course)
        rows = rows.filter(user=request.user)
    elif not (manages_course(request.user, course) and manages(request.user, 'results', course)):
        raise PermissionDenied()
    if request.method == 'POST':
        review = Review(data=request.data)
        review.is_valid(raise_exception=True)
        values = review.validated_data
        with transaction.atomic():
            locked = get_object_or_404(Course.objects.select_for_update(), pk=course_id)
            if not (manages_course(request.user, locked) and manages(request.user, 'results', locked)):
                raise PermissionDenied()
            session = get_object_or_404(rows, pk=values['session'], saved_at__isnull=False)
            state = get_object_or_404(
                ScormState.objects.select_for_update(), package_id=session.package_id, user_id=session.user_id,
                activity=session.activity,
            )
            state.feedback = values['feedback']
            state.feedback_at = timezone.now()
            state.save(update_fields=['feedback', 'feedback_at'])
            audit(request.user, 'scorm.feedback', session.pk, {'course': course.pk})
        return Response({'feedback': state.feedback})
    filters = Filters(data=request.query_params)
    filters.is_valid(raise_exception=True)
    values = filters.validated_data
    if 'before' in values:
        rows = rows.filter(pk__lt=values['before'])
    if values.get('search'):
        rows = rows.filter(user__display_name__icontains=values['search']) | rows.filter(
            user__username__icontains=values['search'],
        )
    feedback = ScormState.objects.filter(user_id=OuterRef('user_id'), package_id=OuterRef('package_id'),
                                         activity=OuterRef('activity'))
    page = list(rows.select_related('user', 'package').only(
        'user__display_name', 'user__username', 'package__title', 'package__version',
        'activity', 'results', 'started_at', 'saved_at', 'centiseconds',
    ).annotate(feedback=Subquery(feedback.values('feedback')[:1])).order_by('-pk')[:PAGE_SIZE + 1])
    # The same manifest can otherwise be decoded once per launch. A page can
    # span multiple uploads with the same SCO identifier and different titles.
    package_ids = {s.package_id for s in page[:PAGE_SIZE] if s.activity}
    manifests = ScormPackage.objects.filter(course=course, pk__in=package_ids).values_list('pk', 'manifest')
    titles = {(pk, item['id']): item['title'] for pk, manifest in manifests for item in manifest.get('activities', [])}
    return Response({
        'items': [_row(s, titles) for s in page[:PAGE_SIZE]],
        'next': page[PAGE_SIZE - 1].pk if len(page) > PAGE_SIZE else None,
    }, headers={'Cache-Control': 'no-store'})

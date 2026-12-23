"""Authenticated feedback on a saved answer. Code editing and submission remain native writes."""
from django.db import transaction
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from rest_framework import serializers
from rest_framework.decorators import api_view, permission_classes
from rest_framework.exceptions import NotFound
from rest_framework.pagination import PageNumberPagination
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from . import judge, views
from .access import AdminOnly
from .i18n import translate
from .models import Attempt
from .previews import finish_preview, own_preview
from .programs import code_results, configured_spec, enqueue, job_data
from .services import available_question_count, run_gate


def run_or_poll(request, owner, question_id):
    if owner.status != 'in_progress':
        return Response({'code': 'attempt_closed'}, status=409)
    question = next((q for q in owner.snapshot[:available_question_count(owner)]
                     if q['type'] == 'code' and q['id'] == question_id), None)
    if not question:
        raise NotFound()
    key = str(question_id)
    if request.method == 'POST':
        data = request.data if isinstance(request.data, dict) else {}
        if (type(data.get('answer_revision')) is not int or data['answer_revision'] != owner.answer_revision
                or data.get('answer') != owner.answers.get(key)):
            return Response({'code': 'answer_conflict', 'answer_revision': owner.answer_revision}, status=409)
        configured_spec(question['solution'])
        result = job_data(enqueue(owner, question, judge.validate_source(data.get('answer'))))
    else:
        result = code_results(owner, [question], owner.answers).get(key)
        if not result or request.query_params.get('id') != result['id']:
            raise NotFound()
    return Response({**result, 'answer_revision': owner.answer_revision}, status=202 if request.method == 'POST' else 200)


@never_cache
@csrf_protect
@api_view(['GET', 'POST'])
@permission_classes([AllowAny])
@transaction.atomic
def attempt_program(request, pk, question_id):
    attempt = get_object_or_404(Attempt.objects.select_for_update(of=('self',)).select_related('exam', 'identity'), pk=pk)
    views.accessible_attempt(request, attempt)
    blocked = run_gate(request, attempt)
    if blocked is not None:
        return blocked
    return run_or_poll(request, attempt, question_id)


@never_cache
@api_view(['GET', 'POST'])
@transaction.atomic
def preview_program(request, pk, question_id):
    preview = own_preview(request, pk)
    if preview.deadline and preview.deadline <= timezone.now():
        finish_preview(preview)
    return run_or_poll(request, preview, question_id)


def bank_program(request, bank, question):
    from .models import ProgramJob
    from .programs import awarded
    if bank.archived:
        raise NotFound()
    if request.method == 'POST':
        data = request.data if isinstance(request.data, dict) else {}
        configured_spec(question['solution'])
        job = enqueue(bank, question, judge.validate_source(data.get('answer')), author=request.user)
    else:
        job = get_object_or_404(ProgramJob, bank=bank, author=request.user)
        if str(job.pk) != request.query_params.get('id') or job.updated_at < bank.updated_at:
            raise NotFound()
    return Response({'code': job_data(job), 'maximum': bank.points,
                     'points': awarded(bank.points, job.result) if job.result else None},
                    status=202 if request.method == 'POST' else 200, headers={'Cache-Control': 'no-store'})


class RetrySubmission(serializers.Serializer):
    job = serializers.UUIDField()
    revision = serializers.DateTimeField()


@never_cache
@api_view(['GET', 'POST'])
@permission_classes([AdminOnly])
def submission_jobs(request):
    """Monitor submitted work only. No learner identities, source, fixtures or output."""
    from .models import ProgramJob
    from .programs import retry_submission
    if request.method == 'POST':
        form = RetrySubmission(data=request.data)
        form.is_valid(raise_exception=True)
        data = form.validated_data
        if not retry_submission(data['job'], data['revision'], request.user):
            return Response({'detail': translate('This entry has already changed. Refresh and try again.')}, status=409)
        return Response({'status': 'queued'}, status=202)
    base = ProgramJob.objects.filter(attempt__status='pending_review', status__in=('failed', 'queued', 'running'))
    counts = base.aggregate(**{name: Count('pk', filter=Q(status=name)) for name in ('failed', 'queued', 'running')})
    rows = base.filter(status='failed').order_by('updated_at', 'pk')
    paginator = PageNumberPagination()
    paginator.page_size = 25
    page = paginator.paginate_queryset(rows.values('pk', 'updated_at', 'attempt__exam__title', 'question_id'), request)
    return Response({'counts': counts, 'pages': paginator.page.paginator.num_pages,
                     'items': [{'job': row['pk'], 'revision': row['updated_at'].isoformat(),
                                'exam': row['attempt__exam__title'], 'question': row['question_id']} for row in page]})

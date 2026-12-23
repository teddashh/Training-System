"""Yaksh integer handles for a native, independently authorized and graded attempt."""
import json
from copy import copy

from django.db import transaction
from django.shortcuts import get_object_or_404
from django.views.decorators.cache import never_cache
from rest_framework.authentication import SessionAuthentication
from rest_framework.decorators import api_view
from rest_framework.exceptions import MethodNotAllowed, NotFound, PermissionDenied
from rest_framework.response import Response

from . import judge, views
from .access import has_results, manages_course
from .course_sessions import released
from .legacy import (
    LEGACY,
    UnsupportedEvaluator,
    identifier,
    invalid,
    payload,
    question_data,
)
from .models import Attempt, Course, LegacyAnswer, LegacySitting
from .programs import configured_spec, enqueue
from .services import (
    answer_provided,
    available_question_count,
    public_attempt,
    question_points,
    run_gate,
)
from .timing import public_deadline


def require_write(request):
    # Original clients use GET for both launch and quit. Require exactly the same
    # CSRF proof as a POST, including Origin / Referer, without changing the URL
    # or request used by native exam security checks.
    if request.method == 'HEAD':
        raise MethodNotAllowed('HEAD')
    if request.method == 'GET':
        unsafe = copy(request._request)
        unsafe.method = 'POST'
        unsafe.csrf_processing_done = False
        SessionAuthentication().enforce_csrf(unsafe)


def summary(sitting):
    attempt = sitting.attempt
    graded = attempt.status == 'graded'
    return {
        'id': sitting.pk, 'question_paper': attempt.exam_id, 'course': sitting.course_id,
        'user': attempt.identity.user_id, 'attempt_number': attempt.number, 'start_time': attempt.started_at,
        'end_time': attempt.submitted_at or public_deadline(attempt.deadline), 'extra_time': attempt.extra_time_minutes,
        'status': 'inprogress' if attempt.status == 'in_progress' else 'completed', 'native_status': attempt.status,
        'percent': attempt.score if graded else None, 'passed': attempt.passed if graded else None,
    }


def paper_data(sitting, public):
    attempt = sitting.attempt
    # Use only the visible slice (serial navigation, post-submit review and
    # missed-only review are all applied by the native serializer).
    questions = [question_data(row) for row in public['questions']]
    answered = [q['id'] for q in questions if answer_provided(public['answers'].get(str(q['id'])))]
    earned = None
    if attempt.status == 'graded':
        earned = round(sum(question_points(q, attempt.answers.get(str(q['id'])), attempt.manual_grades.get(str(q['id'])))
                           for q in attempt.snapshot), 2)
    return {
        **summary(sitting), 'marks_obtained': earned,
        'total_marks': round(sum(row['points'] for row in attempt.snapshot), 2),
        'questions': questions, 'questions_answered': answered,
        'questions_unanswered': [q['id'] for q in questions if q['id'] not in answered],
        'answer_revision': public['answer_revision'], 'saved_answers': public['answers'],
        'answers': list(sitting.legacyanswer_set.filter(question_id__in=answered).order_by('pk').values_list('pk', flat=True)),
        'question_results': public['question_results'], 'allow_skip': public['allow_skip'],
        'question_count': public['question_count'], 'review_available': public['review_available'],
        **{key: public[key] for key in ('run', 'programs_pending', 'code_results') if key in public},
    }


class AnswerPapers(views.Exams):
    def list(self, request, **kwargs):
        if not has_results(request.user):
            raise PermissionDenied()
        rows = LegacySitting.objects.filter(attempt__exam__owner=request.user).select_related(
            'attempt__identity').defer('attempt__snapshot', 'attempt__manual_grades', 'attempt__answers', 'attempt__run')
        for key, field in [('course', 'course_id'), ('question_paper', 'attempt__exam_id'),
                           ('user', 'attempt__identity__user_id')]:
            if key in request.query_params:
                rows = rows.filter(**{field: identifier(request.query_params[key])})
        if 'status' in request.query_params:
            status = request.query_params['status']
            if status not in ('inprogress', 'completed'):
                raise invalid()
            rows = rows.filter(attempt__status='in_progress') if status == 'inprogress' else rows.exclude(attempt__status='in_progress')
        return Response([summary(row) for row in rows.order_by('-pk')])

    def start(self, request, course_id=None, quiz_id=None, **kwargs):
        require_write(request)
        raw = quiz_id is None
        if raw:
            data = payload(request)
            course_id = identifier(data.get('course'))
            quiz_id = identifier(data.get('question_paper'))
            number = identifier(data.get('attempt_number'))
        self.kwargs = {'pk': identifier(quiz_id)}
        with transaction.atomic():
            course = get_object_or_404(Course.objects.select_for_update(no_key=True), pk=identifier(course_id))
            if not released(course) or not (manages_course(request.user, course) or
                    course.enrollments.filter(user=request.user, status='approved').exists()):
                raise NotFound()
            if not course.assessment_links.filter(exam_id=quiz_id).exists():
                raise NotFound()
            try:
                # Respect all native admission, browser, budget and timing gates.
                native = super().start(request, pk=quiz_id)
            except PermissionDenied as exc:
                # A denied retry may have finalized the previous expired sitting.
                denial = exc
            else:
                public = native.data
                if raw and number != public['number']:
                    raise invalid()
                attempt = Attempt.objects.select_related('identity').get(pk=public['id'])
                sitting, created = LegacySitting.objects.get_or_create(attempt=attempt, defaults={'course': course})
                if sitting.course_id != course.pk:
                    raise invalid()
                paper = paper_data(sitting, public)
                remaining = public['deadline'] - public['server_time'] if public['deadline'] else None
                result = paper if raw else {'answerpaper': paper,
                    'time_left': max(0, int(remaining.total_seconds())) if remaining is not None else None}
                return Response(result, status=201 if created else 200)
        raise denial


def owned_sitting(request, **lookup):
    sitting = get_object_or_404(
        LegacySitting.objects.select_related('attempt__identity', 'attempt__exam').select_for_update(of=('attempt',)),
        attempt__identity__user=request.user, **lookup)
    views.accessible_attempt(request, sitting.attempt)
    return sitting, run_gate(request, sitting.attempt)


def answer_value(question, data):
    kind = question['type']
    if kind not in LEGACY or data.get('type', LEGACY[kind]) != LEGACY[kind] or data.get('files') or data.get('code'):
        raise UnsupportedEvaluator()
    if 'answer' not in data:
        raise invalid()
    raw = data['answer']
    values = raw if isinstance(raw, list) else [raw]
    if kind in ('single', 'multiple', 'ordering'):
        if len(values) > len(question['options']):
            raise invalid()
        indices = [identifier(value) - 1 for value in values]
        if len(set(indices)) != len(indices):
            raise invalid()
        return indices
    if len(values) != 1:
        raise invalid()
    value = values[0]
    return str(value) if kind in ('integer', 'numeric') and type(value) in (int, float) else value


def revision(data):
    value = data.get('answer_revision')
    if isinstance(value, str) and value.isascii() and value.isdecimal() and len(value) <= 10:
        return int(value)
    return value


@never_cache
@api_view(['POST'])
@transaction.atomic
def validate(request, answerpaper_id, question_id, **kwargs):
    sitting, blocked = owned_sitting(request, pk=identifier(answerpaper_id))
    if blocked is not None:
        return blocked
    attempt = sitting.attempt
    if attempt.status != 'in_progress':
        return Response({'code': 'attempt_closed'}, status=409)
    question = next((q for q in attempt.snapshot[:available_question_count(attempt)] if q['id'] == question_id), None)
    if not question:
        raise NotFound()
    if request.FILES:
        raise UnsupportedEvaluator()
    data = payload(request)
    answers = {**attempt.answers, str(question_id): answer_value(question, data)}
    conflict = views.save_attempt_answers(attempt, answers, revision(data), submitting=False)
    if conflict is not None:
        return conflict
    status = 'saved'
    if question['type'] == 'code':
        configured_spec(question['solution'])
        source = judge.validate_source(answers[str(question_id)])
        job = enqueue(attempt, question, source)
        status = job.status
        # Each code submission has its own poll handle, even on a retry.
        sitting.legacyanswer_set.filter(question_id=question_id).delete()
    answer, _ = LegacyAnswer.objects.get_or_create(sitting=sitting, question_id=question_id)
    return Response({'uid': answer.pk, 'status': status, 'success': None, 'answer_revision': attempt.answer_revision,
                     'answerpaper': paper_data(sitting, public_attempt(attempt))})


@never_cache
@api_view(['GET'])
@transaction.atomic
def poll(request, uid, **kwargs):
    sitting, blocked = owned_sitting(request, legacyanswer__pk=identifier(uid))
    if blocked is not None:
        return blocked
    attempt = sitting.attempt
    answer = sitting.legacyanswer_set.get(pk=uid)
    key = str(answer.question_id)
    if key not in attempt.answers:
        raise NotFound()
    result = {'uid': uid, 'status': 'saved', 'success': None}
    public = public_attempt(attempt)
    if any(q['type'] == 'code' and q['id'] == answer.question_id for q in attempt.snapshot):
        job = public['code_results'].get(key)
        if not job and attempt.status == 'in_progress':
            raise NotFound()
        result['status'] = job['status'] if job else 'withheld'
        if job and job['status'] == 'done':
            verdict = {**job['result'], 'success': job['result']['passed'], 'error': None}
            result.update(success=verdict['success'], result=json.dumps(verdict))
        return Response(result)
    if attempt.status == 'graded':
        outcome = public['question_results'].get(key)
        if outcome:
            verdict = {'success': outcome == 'correct', 'error': None, 'outcome': outcome}
            result.update(**verdict, status='done', result=json.dumps(verdict))
        else:
            result.update(status='withheld')
    return Response(result)


@never_cache
@api_view(['GET', 'POST'])
@transaction.atomic
def quit_quiz(request, answerpaper_id, **kwargs):
    require_write(request)
    sitting, blocked = owned_sitting(request, pk=identifier(answerpaper_id))
    if blocked is not None:
        return blocked
    attempt = sitting.attempt
    if attempt.status == 'in_progress':
        data = request.query_params if request.method == 'GET' else payload(request)
        conflict = views.save_attempt_answers(attempt, attempt.answers, revision(data), submitting=True)
        if conflict is not None:
            return conflict
    return Response(paper_data(sitting, public_attempt(attempt)))

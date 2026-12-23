"""A learner's ungraded, resumable exercise set, separate from exam attempts."""
import uuid

from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.response import Response

from .i18n import translate
from .models import Exam, PracticeProgress
from .programs import awarded, code_results, configured_spec, enqueue, safe_question
from .services import (
    answer_provided,
    in_exam_audience,
    question_points,
    validate_answers,
)

HIDDEN = {"solution", "answer_matching", "answer_tolerances", "explanation"}
NO_STORE = {"Cache-Control": "no-store"}


@transaction.atomic
def practice(request, pk):
    writing = request.method == "POST"
    if not str(pk).isascii() or not str(pk).isdigit() or len(str(pk)) > 18:
        raise PermissionDenied()
    # Use the same lock order as exam edits and starts. A stale tab cannot
    # overwrite another answer, even on the first write after a set change.
    exams = Exam.objects.select_for_update(no_key=True) if writing else Exam.objects
    exam = get_object_or_404(exams, pk=pk, published=True, practice_version__isnull=False)
    now = timezone.now()
    if ((exam.starts_at and now < exam.starts_at) or (exam.ends_at and now >= exam.ends_at)
            or not in_exam_audience(exam, request.user)):
        raise PermissionDenied()
    records = PracticeProgress.objects.select_for_update() if writing else PracticeProgress.objects
    progress = records.filter(exam=exam, user=request.user).first()
    if not progress:
        progress = PracticeProgress(exam=exam, user=request.user)
    if progress.version != exam.practice_version:
        progress.version = progress.revision = exam.practice_version
        progress.answers = {}

    if writing:
        data = request.data if isinstance(request.data, dict) else {}
        if data.get('revision') != str(progress.revision):
            return Response({'detail': translate('Practice changed. Reopen the exercise to continue.')},
                            status=409, headers=NO_STORE)
        key, answer, seconds = data.get('question'), data.get('answer'), data.get('seconds', 0)
        question = next((q for q in exam.practice if q['id'] == key), None)
        if type(key) is not int or not question or type(seconds) is not int or not 0 <= seconds <= 86400:
            raise ValidationError(translate('Invalid answer format.'))
        validate_answers({str(key): answer}, [question])
        if not answer_provided(answer):
            raise ValidationError(translate('Invalid answer format.'))
        old = progress.answers.get(str(key), {})
        progress.answers[str(key)] = {
            'answer': answer, 'tries': old.get('tries', 0) + 1, 'seconds': old.get('seconds', 0) + seconds,
        }
        progress.revision = uuid.uuid4()
        progress.save()
        if question['type'] == 'code':
            configured_spec(question['solution'])
            enqueue(progress, question, answer)

    results = {}
    programs = code_results(progress, exam.practice, progress.answers)
    questions = [safe_question(q) for q in exam.practice]
    for q in questions:
        key = str(q['id'])
        row = progress.answers.get(key)
        if not row:
            continue
        result = {**row, 'points': question_points(q, row['answer']), **{name: q[name] for name in HIDDEN}}
        if key in programs:
            result['code'] = programs[key]
            if programs[key]['status'] == 'done':
                result['points'] = awarded(q['points'], programs[key]['result'])
        results[key] = result
    return Response({
        'revision': str(progress.revision),
        'questions': [{key:value for key, value in q.items() if key not in HIDDEN} for q in questions],
        'results': results,
    }, headers=NO_STORE)

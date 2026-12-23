"""Yaksh authoring vocabulary over the native bank, course and versioned exam services."""
from decimal import Decimal, InvalidOperation
from html import escape, unescape
from typing import ClassVar

from django.db import transaction
from django.db.models import Prefetch
from django.shortcuts import get_object_or_404
from django.utils.html import strip_tags
from rest_framework.exceptions import (
    APIException,
    NotFound,
    PermissionDenied,
    ValidationError,
)
from rest_framework.response import Response

from . import judge
from .access import has_exams
from .bank_exchange import convert_question
from .i18n import translate
from .models import (
    BankQuestion,
    Exam,
    LegacyQuestionSet,
    LegacyQuestionSource,
    Question,
)
from .operations import QuestionBank
from .serializers import BankQuestionSerializer
from .views import Courses, Exams

KINDS = {'mcq': 'single', 'mcc': 'multiple', 'string': 'short', 'float': 'numeric',
         'integer': 'integer', 'arrange': 'ordering', 'essay': 'essay', 'code': 'code'}
LEGACY = {native: old for old, native in KINDS.items()}


class UnsupportedEvaluator(APIException):
    status_code = 422

    def __init__(self):
        super().__init__(translate('Code execution and file grading are unavailable. No submission was processed.'))


def invalid():
    return ValidationError(translate('Check the required fields.'))


def identifier(value):
    if type(value) is int and 0 < value < 2**63:
        return value
    if isinstance(value, str) and value.isascii() and value.isdecimal() and len(value) <= 19:
        return identifier(int(value))
    raise invalid()


def payload(request):
    if not isinstance(request.data, dict):
        raise invalid()
    if hasattr(request.data, 'getlist'):
        arrays = {'fixed_questions', 'random_questions', 'tags', 'options', 'solution', 'answer'}
        return {k: request.data.getlist(k) if k in arrays else request.data[k] for k in request.data}
    return request.data


def enforce_author(request, data):
    if not has_exams(request.user) or any(
        key in data and identifier(data[key]) != request.user.pk for key in ('creator', 'user')
    ):
        raise PermissionDenied()


def course_data(course, row):
    # All timing, hidden-course and registration gates run in the native view and serializer first.
    units = [{'type': 'lesson', 'lesson': block, 'quiz': None} for block in row['blocks']]
    for assessment in row['assessments']:
        units.append({'type': 'quiz', 'lesson': None, 'quiz': {
            'id': assessment['id'], 'description': assessment['title'], 'active': assessment['published'],
            'start_date_time': assessment['starts_at'], 'end_date_time': assessment['ends_at'],
            'available_to_me': assessment['available_to_me'],
        }})
    return {'id': row['id'], 'name': row['title'], 'instructions': row['description'], 'active': row['published'],
            'enrollment': 'default' if row['requires_approval'] else 'open', 'hidden': row['hidden'],
            'created_on': row['created_at'], 'creator': course.owner_id, 'code': None,
            'start_enroll_time': row['enrollment_opens_at'], 'end_enroll_time': row['enrollment_closes_at'],
            'learning_module': [{'id': row['id'], 'name': row['title'], 'learning_unit': units}] if units else []}


class CourseList(Courses):
    def list(self, request, **kwargs):
        courses = self.get_queryset().filter(enrollments__user=request.user, enrollments__status='approved')
        rows = self.get_serializer(courses, many=True).data
        return Response([course_data(course, row) for course, row in zip(courses, rows, strict=True)])

    def retrieve(self, request, **kwargs):
        course = self.get_object()
        return Response(course_data(course, self.get_serializer(course).data))


def question_data(row, *, author=None):
    """Choice identifiers refer to the option order of this exact copy, starting at one."""
    kind = LEGACY.get(row['type'])
    if not kind:
        raise UnsupportedEvaluator()
    choices = [{'id': i + 1, 'options': escape(option, quote=False)}
               for i, option in enumerate(row.get('options', []))]
    text = escape(row['description'], quote=False)
    result = {'id': row['id'], 'description': text, 'summary': row.get('topic') or text[:100],
              'type': kind, 'points': row['points'], 'test_cases': choices, 'active': not row.get('archived', False),
              'language': row.get('language') or 'python'}
    if kind == 'code':
        program = row['solution'][0] if author is not None else row['program']
        result.update(language=program['language'], snippet=program.get('starter_code', ''))
    if row.get('figure'):
        result.update({k: row[k] for k in ('figure', 'figure_alt', 'figure_caption') if k in row})
    if author is not None:
        solution = row['solution']
        result.update(user=author, tags=row.get('tags', []), solution=solution, topic=row.get('topic'),
                      explanation=row.get('explanation', ''), grading_guide=row.get('grading_guide', ''),
                      partial_grading=row.get('partial_grading', False))
        if kind in ('mcq', 'mcc'):
            for index, case in enumerate(choices):
                case['correct'] = index in solution
        elif kind == 'arrange':
            result['correct_order'] = solution
        elif kind not in ('essay', 'code'):
            for index, value in enumerate(solution):
                case = {'correct': value, 'test_case_type': kind + 'testcase'}
                if kind == 'string':
                    case['string_check'] = 'normalized'
                for field, key in [('answer_matching', 'string_check'), ('answer_tolerances', 'error_margin')]:
                    if index < len(row.get(field, [])):
                        case[key] = row[field][index]
                choices.append(case)
    return result


def program_input(data, cases):
    """Import declarative checks only. Never interpret Yaksh hooks or command-line arguments."""
    if not judge.available_languages():
        raise UnsupportedEvaluator()
    if not cases:
        spec = data.get('solution')
        if not isinstance(spec, list) or len(spec) != 1 or not isinstance(spec[0], dict):
            raise UnsupportedEvaluator()
        return [judge.validate_spec(spec[0])]
    language = data.get('language')
    if language not in judge.available_languages():
        raise UnsupportedEvaluator()
    if not isinstance(cases, list) or len(cases) > 20:
        raise invalid()
    tests = []
    for case in cases:
        if not isinstance(case, dict) or case.get('test_case_args'):
            raise UnsupportedEvaluator()
        kind = case.get('test_case_type')
        if kind == 'stdiobasedtestcase':
            test = {'kind': 'stdin', 'stdin': case.get('expected_input') or '', 'expected': case.get('expected_output')}
        elif kind == 'standardtestcase':
            test = {'kind': 'assertion', 'harness': case.get('test_case')}
        elif kind == 'hooktestcase' and 'expected_output' in case:
            test = {'kind': 'custom', 'harness': case.get('hook_code'), 'expected': case['expected_output']}
        else:
            raise UnsupportedEvaluator()
        weight = case.get('weight', 1)
        test['weight'] = int(weight) if type(weight) is float and weight.is_integer() else weight
        tests.append(test)
    return [judge.validate_spec({'language': language, 'starter_code': data.get('snippet', ''), 'tests': tests})]


def question_input(data):
    kind = data.get('type')
    if not isinstance(kind, str) or not isinstance(data.get('description'), str):
        raise invalid()
    if (kind not in KINDS or (kind != 'code' and data.get('snippet'))
            or any(data.get(key) for key in ('code', 'grade_assignment_upload', 'files'))):
        raise UnsupportedEvaluator()
    values = {key: data[key] for key in ('description', 'options', 'solution', 'points', 'answer_matching',
              'answer_tolerances', 'explanation', 'partial_grading', 'tags', 'topic', 'grading_guide') if key in data}
    values.update(type=KINDS[kind], points=data.get('points', 1), description=unescape(strip_tags(data['description'])))
    if 'summary' in data:
        values['topic'] = data['summary']
    if data.get('language') in ('en', 'zh-TW', 'es'):
        values['language'] = data['language']
    if 'active' in data:
        if type(data['active']) is not bool:
            raise invalid()
        values['archived'] = not data['active']
    cases = data.get('test_cases', data.get('testcase'))
    if kind == 'code':
        values['solution'] = program_input(data, cases)
    elif cases:
        if not isinstance(cases, list) or len(cases) > 20 or any(not isinstance(case, dict) for case in cases):
            raise invalid()
        evaluator = ('mcq' if kind == 'mcc' else kind) + 'testcase'
        if any(case.get('test_case_type', evaluator) != evaluator for case in cases):
            raise UnsupportedEvaluator()
        if kind == 'string':
            # Native questions also support normalized matching. Preserve it
            # on GET/PUT without relaxing the rules for importing Yaksh files.
            values['solution'] = [case.get('correct') for case in cases]
            values['answer_matching'] = [case.get('string_check') for case in cases]
        else:
            try:
                adapted = convert_question({'type': kind, 'description': data['description'], 'testcase': cases,
                                            'correct_order': data.get('correct_order'), 'points': values['points']})
            except (ValueError, TypeError, KeyError):
                raise invalid() from None
            for field in ('options', 'solution', 'answer_tolerances'):
                if field in adapted:
                    values[field] = adapted[field]
    elif isinstance(values.get('solution'), str):
        values['solution'] = [values['solution']]
    if not values.get('description'):
        raise invalid()
    return values


class Questions(QuestionBank):
    http_method_names: ClassVar = ['get', 'post', 'put', 'delete', 'head', 'options']

    def get_queryset(self):
        return super().get_queryset().filter(owner=self.request.user, archived=False)

    def list(self, request, **kwargs):
        rows = self.get_queryset()
        if 'type' in request.query_params:
            rows = rows.filter(type=KINDS.get(request.query_params['type'], ''))
        return Response([question_data(row, author=request.user.pk) for row in self.get_serializer(rows, many=True).data])

    def retrieve(self, request, **kwargs):
        return Response(question_data(self.get_serializer(self.get_object()).data, author=request.user.pk))

    @transaction.atomic
    def write(self, request, pk=None, **kwargs):
        data = payload(request)
        enforce_author(request, data)
        row = get_object_or_404(self.get_queryset().select_for_update(of=('self',)), pk=pk) if pk else None
        if request.FILES:
            raise UnsupportedEvaluator()
        form = self.get_serializer(row, data=question_input(data))
        form.is_valid(raise_exception=True)
        if row:
            self.perform_update(form)
        else:
            self.perform_create(form)
        return Response(question_data(form.data, author=request.user.pk), status=200 if row else 201)

    def destroy(self, request, **kwargs):
        form = self.get_serializer(self.get_object(), data={'archived': True}, partial=True)
        form.is_valid(raise_exception=True)
        self.perform_update(form)
        return Response(status=204)


def quiz_data(exam):
    return {'id': exam.pk, 'creator': exam.owner_id, 'description': exam.title, 'instructions': exam.description,
            'active': exam.published, 'duration': exam.duration_minutes, 'start_date_time': exam.starts_at,
            'end_date_time': exam.ends_at, 'pass_criteria': exam.pass_score, 'attempts_allowed': exam.max_attempts,
            'time_between_attempts': exam.retry_interval_minutes / 60, 'allow_skip': exam.allow_skip}


class Quizzes(Exams):
    http_method_names: ClassVar = ['get', 'post', 'put', 'delete', 'head', 'options']

    def get_queryset(self):
        if not has_exams(self.request.user):
            raise PermissionDenied()
        rows = Exam.objects.filter(owner=self.request.user).order_by('pk')
        term = self.request.query_params.get('search', '').strip()[:200] if self.action == 'list' else ''
        return rows.filter(title__icontains=term) if term else rows

    def list(self, request, **kwargs):
        return Response([quiz_data(row) for row in self.get_queryset()])

    def retrieve(self, request, **kwargs):
        return Response(quiz_data(self.get_object()))

    @transaction.atomic
    def write(self, request, pk=None, **kwargs):
        data = payload(request)
        enforce_author(request, data)
        exam = get_object_or_404(self.get_queryset().select_for_update(no_key=True), pk=pk) if pk else None
        fields = {'description': 'title', 'instructions': 'description', 'active': 'published',
                  'duration': 'duration_minutes', 'pass_criteria': 'pass_score', 'attempts_allowed': 'max_attempts',
                  'start_date_time': 'starts_at', 'end_date_time': 'ends_at', 'allow_skip': 'allow_skip'}
        values = {dst: data[src] for src, dst in fields.items() if src in data}
        if not values.get('title') or data.get('is_exercise') or data.get('is_trial'):
            raise invalid()
        if not exam:
            values.update(style='standard', allow_response_review=False, duration_minutes=data.get('duration', 20),
                          pass_score=data.get('pass_criteria', 40))
            if data.get('course') is not None:
                values.update(course=identifier(data['course']), audience='course')
        if 'time_between_attempts' in data:
            try:
                hours = Decimal(str(data['time_between_attempts']))
                if not hours.is_finite() or not 0 <= hours <= 8760 or hours * 60 != int(hours * 60):
                    raise invalid()
                values['retry_interval_minutes'] = int(hours * 60)
            except InvalidOperation:
                raise invalid() from None
        form = self.get_serializer(exam, data=values, partial=bool(exam))
        form.is_valid(raise_exception=True)
        if exam:
            self.perform_update(form)
        else:
            self.perform_create(form)
        return Response(quiz_data(form.instance), status=200 if exam else 201)

    def destroy(self, request, **kwargs):
        self.get_object()  # Legacy authoring remains narrower than the global administrator scope.
        return super().destroy(request, pk=kwargs['pk'])


def paper_data(exam):
    fixed, pools = [], []
    total = sum(rule['points'] * rule['count'] for rule in exam.question_pools)
    native = []
    for row in exam.questions.all():
        source = getattr(row, 'legacy_source', None)
        if not row.pool:
            total += row.points
            if source:
                fixed.append(source.bank_id)
        if not source:
            native.append(row.pk)
        elif source.pool_id and source.pool_id not in pools:
            pools.append(source.pool_id)
    return {'id': exam.pk, 'quiz': exam.pk, 'fixed_questions': fixed, 'random_questions': pools,
            'native_questions': native, 'question_pools': exam.question_pools, 'questions_per_attempt': exam.questions_per_attempt,
            'shuffle_questions': exam.shuffle_questions, 'total_marks': None if exam.questions_per_attempt else round(total, 2)}


def selected_questions(data, user):
    fixed, random = data.get('fixed_questions', []), data.get('random_questions', [])
    if not isinstance(fixed, list) or not isinstance(random, list) or len(fixed) + len(random) > 200:
        raise invalid()
    selections = [(identifier(pk), None) for pk in fixed]
    pools = []
    existing = LegacyQuestionSet.objects.filter(owner=user).in_bulk([identifier(v) for v in random if not isinstance(v, dict)])
    for ref in random:
        if isinstance(ref, dict):
            members = ref.get('questions')
            if not isinstance(members, list) or not isinstance(ref.get('name'), str):
                raise invalid()
            pool = LegacyQuestionSet(owner=user, name=ref['name'], draw=ref.get('num_questions'),
                                     points=ref.get('marks'), bank_ids=[identifier(pk) for pk in members])
        else:
            pool = existing.get(identifier(ref))
            if not pool:
                raise NotFound()
        pools.append(pool)
        selections.extend((pk, pool) for pk in pool.bank_ids)
    ids = [pk for pk, _ in selections]
    if not ids or len(ids) > 200 or len(ids) != len(set(ids)):
        raise invalid()
    bank = BankQuestion.objects.filter(owner=user, archived=False).select_related('figure').defer('figure__data').in_bulk(ids)
    if len(bank) != len(ids):
        raise NotFound()
    questions = []
    for index, (pk, pool) in enumerate(selections):
        source = BankQuestionSerializer(bank[pk]).data
        values = {key: value for key, value in source.items() if key not in
                  ('id', 'category', 'topic', 'tags', 'language', 'archived', 'updated_at')}
        if values.get('figure'):
            values['figure'] = values['figure']['key']
        questions.append({**values, 'position': index, 'pool': pool.name if pool else ''})
    return {'questions': questions, 'questions_per_attempt': None, 'shuffle_questions': data.get('shuffle_questions', False),
            'question_pools': [{'name': p.name, 'count': p.draw, 'points': p.points} for p in pools]}, selections


class Papers(Quizzes):
    def get_queryset(self):
        rows = super().get_queryset().filter(questions__isnull=False).distinct()
        if self.action == 'list' and 'quiz' in self.request.query_params:
            rows = rows.filter(pk=identifier(self.request.query_params['quiz']))
        return rows.prefetch_related(Prefetch('questions', queryset=Question.objects.select_related('legacy_source')))

    def list(self, request, **kwargs):
        return Response([paper_data(row) for row in self.get_queryset()])

    def retrieve(self, request, **kwargs):
        return Response(paper_data(self.get_object()))

    @transaction.atomic
    def write(self, request, pk=None, **kwargs):
        data = payload(request)
        enforce_author(request, data)
        removing = request.method == 'DELETE'
        quiz = pk if removing else identifier(data.get('quiz'))
        if pk and quiz != pk:
            raise invalid()
        exam = get_object_or_404(Exam.objects.select_for_update(no_key=True), pk=quiz, owner=request.user)
        if exam.questions.exists() != bool(pk):
            if pk:
                raise NotFound()
            return Response({'error': 'Already exists'}, status=409)
        if removing:
            if data.get('confirm_title') != exam.title:
                raise ValidationError(translate('Enter the exact title to confirm deletion.'))
            values = {'questions': [], 'question_pools': [], 'questions_per_attempt': None, 'published': False}
            selections = []
        else:
            values, selections = selected_questions(data, request.user)
        form = self.get_serializer(exam, data=values, partial=True)
        form.is_valid(raise_exception=True)
        self.perform_update(form)
        if removing:
            return Response(status=204)
        sources = []
        for question, (bank_id, pool) in zip(exam.questions.all(), selections, strict=True):
            if pool and not pool.pk:
                pool.save()
            sources.append(LegacyQuestionSource(question=question, bank_id=bank_id, pool=pool))
        LegacyQuestionSource.objects.bulk_create(sources)
        return Response(paper_data(self.get_queryset().get(pk=quiz)), status=200 if pk else 201)

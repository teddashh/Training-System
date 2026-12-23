"""Prepare automatic scores against the submitted paper, never the live question bank."""
from rest_framework import serializers
from rest_framework.exceptions import ValidationError

from .i18n import translate
from .models import Attempt
from .reporting import question_variant
from .serializers import QuestionSerializer
from .services import question_points


class RegradeScope(serializers.Serializer):
    scope = serializers.ChoiceField(choices=['exam', 'learner', 'attempt'])
    attempt_id = serializers.UUIDField(required=False)

    def validate(self, values):
        if (values['scope'] == 'exam') == ('attempt_id' in values):
            raise ValidationError(translate('Choose a submitted attempt for this scope.'))
        return values


class RegradeInput(RegradeScope):
    reason = serializers.CharField(max_length=500)
    action = serializers.ChoiceField(choices=['rescore', 'full_credit', 'replace'])
    variant = serializers.RegexField(r'^[0-9a-f]{24}$', required=False)
    correction = serializers.DictField(required=False)

    def validate(self, values):
        super().validate(values)
        if (set(self.initial_data) - set(self.fields)
                or (values['action'] == 'replace') != ('correction' in values)
                or (values['action'] != 'rescore' and 'variant' not in values)):
            raise ValidationError(translate('Choose one frozen question and a valid correction.'))
        return values


def submissions(exam, values):
    rows = Attempt.objects.filter(exam=exam, status__in=['graded', 'pending_review']).order_by('pk')
    if values['scope'] == 'exam':
        return rows
    selected = rows.filter(pk=values['attempt_id'])
    if values['scope'] == 'attempt':
        return selected
    return rows.filter(identity__in=selected.values('identity_id'))


def normalized_question(question):
    """Display the same option indices across all shuffles of one saved variant."""
    options = question.get('options', [])
    order = sorted(range(len(options)), key=options.__getitem__)
    solution = question['solution']
    if options:
        solution = [order.index(i) for i in solution]
    return {**question, 'options': [options[i] for i in order], 'solution': solution}


def choices(exam, params):
    scope = RegradeScope(data=params)
    scope.is_valid(raise_exception=True)
    variants = {}
    papers = submissions(exam, scope.validated_data).values_list('snapshot', flat=True)
    for paper in papers.iterator(chunk_size=100):
        for q in paper:
            if q['type'] == 'essay':
                continue
            variant = question_variant(q)
            if variant not in variants:
                variants[variant] = {**normalized_question(q), 'variant': variant, 'count': 0}
            variants[variant]['count'] += 1
    return {'questions': sorted(variants.values(), key=lambda q: (q['id'], q['variant']))}


def corrected_key(q, correction):
    # Validate new keys by the same rules used when creating questions. Any
    # change to the question text, maximum, type, figure or options is forbidden.
    allowed = {'solution'}
    if q['type'] == 'numeric':
        allowed.add('answer_tolerances')
    if q['type'] == 'short':
        allowed.add('answer_matching')
    options = q.get('options', [])
    if (not set(correction) <= allowed or 'solution' not in correction
            or any(not isinstance(v, list) for v in correction.values())
            or any(not isinstance(mode, str) for mode in correction.get('answer_matching', []))
            or len(set(options)) != len(options)):
        raise ValidationError(translate('Choose one frozen question and a valid correction.'))
    data = QuestionSerializer().validate({'type': q['type'], 'options': sorted(options), **correction})
    if options:
        solution = data['solution']
        if len(set(solution)) != len(solution):
            raise ValidationError(translate('Choose one frozen question and a valid correction.'))
        data['solution'] = [options.index(data['options'][i]) for i in solution]
    return {**q, **{k: data[k] for k in allowed}}


def automatic_marks(attempt, values):
    """Keep instructor and CSV points. Only earlier automatic corrections are reversible."""
    marks = {}
    eligible = False
    skipped = 0
    changes = []
    variant = values.get('variant')
    for question in attempt.snapshot:
        if question['type'] in ('essay', 'code') or (variant and question_variant(question) != variant):
            continue
        key = str(question['id'])
        before = attempt.manual_grades.get(key, {})
        if before.get('points') is not None and before.get('source') != 'regrade':
            skipped += 1
            continue
        eligible = True
        action = values['action']
        answer = attempt.answers.get(key)
        if action == 'rescore':
            if before.get('source') != 'regrade' or before.get('points') is None:
                continue
            points = None
        elif action == 'full_credit':
            points = question['points']
        else:
            points = question_points(corrected_key(question, values['correction']), answer)
        after = {'source': 'regrade', 'points': points, 'feedback': before.get('feedback', '')}
        marks[key] = after
        changes.append({
            'attempt_id': str(attempt.pk), 'person': attempt.identity.label, 'number': attempt.number,
            'question_id': question['id'], 'question': question['description'], 'maximum_points': question['points'],
            'before_points': question_points(question, answer, before), 'after_points': question_points(question, answer, after),
            'before_feedback': before.get('feedback', ''), 'after_feedback': after['feedback'],
            'before_review': before or None, 'after_review': after,
        })
    return marks if eligible or (not variant and values['action'] == 'rescore') else None, changes, skipped

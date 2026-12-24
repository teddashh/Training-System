"""Course progress and grades from recorded enrollment and released exam evidence."""
import json
import re
from decimal import ROUND_HALF_UP, Decimal
from hashlib import sha256

from django.db import transaction
from django.db.models import Max
from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.response import Response

from .access import has_results, manages_course, sees_results
from .attendance import complete_ended_sessions
from .course_sessions import released
from .csv_exports import csv_bytes
from .i18n import translate
from .models import Attempt, Course, Enrollment, ScormState
from .services import audit, exam_audience_sets, visible_exam


class Band(serializers.Serializer):
    label = serializers.CharField(max_length=40)
    minimum = serializers.IntegerField(min_value=0, max_value=100)


class Weight(serializers.Serializer):
    id = serializers.IntegerField(min_value=1)
    weight = serializers.IntegerField(min_value=1, max_value=100)


class Policy(serializers.Serializer):
    name = serializers.CharField(max_length=100)
    visible = serializers.BooleanField()
    course_weight = serializers.IntegerField(min_value=0, max_value=100)
    exams = Weight(many=True, max_length=100)
    ranges = Band(many=True, min_length=1, max_length=20)

    def validate(self, data):
        bands = data['ranges']
        bands.sort(key=lambda item: -item['minimum'])
        if (bands[-1]['minimum'] != 0 or len({b['minimum'] for b in bands}) != len(bands)
                or len({b['label'].casefold() for b in bands}) != len(bands)):
            raise ValidationError(translate('Use distinct grade labels and minimum scores. Start at zero.'))
        exams = data['exams']
        ids = {item['id'] for item in exams}
        if len(ids) != len(exams) or ids - self.context['exams']:
            raise ValidationError(translate('Use each linked exam at most once.'))
        if data['course_weight'] + sum(item['weight'] for item in exams) != 100:
            raise ValidationError(translate('The weights must add up to 100%.'))
        return data


class EditPolicy(serializers.Serializer):
    revision = serializers.IntegerField(min_value=0)
    policy = Policy(allow_null=True)


def native_modules(blocks):
    """A heading starts a section. A stale or reordered section cannot mark its replacement complete."""
    starts = [i for i, block in enumerate(blocks) if i == 0 or block.get('type') == 'heading']
    modules = []
    for index, start in enumerate(starts):
        end = starts[index+1] if index+1 < len(starts) else len(blocks)
        content = json.dumps([start, blocks[start:end]], sort_keys=True).encode()
        title = blocks[start].get('text', '')[:200] if blocks[start].get('type') == 'heading' else ''
        modules.append({'id': sha256(content).hexdigest()[:24], 'title': title, 'end': end-1})
    return modules


def module_summary(modules, row):
    dates = row.completed_modules if row else {}
    return [{**item, 'completed': item['id'] in dates, 'completed_at': dates.get(item['id'])} for item in modules]


def lesson_sections(course):
    return [{'id': row.completion_key, 'title': row.title}
            for row in course.lessons.filter(published=True).only('id', 'edition', 'title')]


def complete_modules(course, user, data, *, lesson=None):
    """Caller holds the course lock and checks access and lesson timing."""
    modules = native_modules(course.blocks)
    selected = 'module' in data
    if selected and not any(item['id'] == data['module'] for item in modules):
        raise ValidationError(translate('This section changed. Open the course again.'))
    now = timezone.now()
    row, _ = Enrollment.objects.get_or_create(course=course, user=user)
    if lesson:
        row.completed_modules.setdefault(lesson.completion_key, now.isoformat())
    for item in modules:
        if (item['id'] == lesson.section if lesson else not selected or item['id'] == data['module']):
            row.completed_modules.setdefault(item['id'], now.isoformat())
    result = module_summary(modules, row)
    if not row.completed_at:
        combined = result + module_summary(lesson_sections(course), row)
        row.progress = sum(item['completed'] for item in combined) * 100 // len(combined)
        row.progress_known = True
        if row.progress == 100:
            row.completed_at = now
    row.save(update_fields=['progress', 'progress_known', 'completed_at', 'completed_modules', 'updated_at'])
    return {'progress': row.progress, **({'modules': result} if selected else {})}


def objective_evidence(cmi):
    # Never return learner responses, descriptions or suspend data.
    states = {}
    for key, value in cmi.items():
        match = re.fullmatch(r'cmi\.objectives\.(\d{1,6})\.(?:completion_status|status)', key)
        if match:
            states[int(match[1])] = value in ('passed', 'completed')
    return [{'title': '', 'completed': states[index], 'completed_at': None} for index in sorted(states)]


def grade(policy, progress, scores):
    if not policy or (policy['course_weight'] and progress is None):
        return None, None
    total = Decimal((progress or 0) * policy['course_weight'])
    for exam in policy['exams']:
        value = scores.get(exam['id'])
        if value is None:
            return None, None
        total += Decimal(str(value)) * exam['weight']
    score = (total / 100).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
    band = next(item['label'] for item in policy['ranges'] if score >= item['minimum'])
    return float(score), band


def qualifications(rows, exam_courses):
    """Return (status, earned_at) per approved seat. Dedicated papers belong to one course."""
    if not exam_courses:
        return {}
    required = {}
    for exam, course in exam_courses.items():
        required.setdefault(course, set()).add(exam)
    seats = {(row.user_id, row.course_id): row.completed_at for row in rows
             if row.status == 'approved' and row.course_id in required}
    passed, pending, failed = {}, {}, {}
    users = {user for (user, _), completed in seats.items() if completed}
    evidence = Attempt.objects.filter(identity__user_id__in=users, exam_id__in=exam_courses,
                                      status__in=['graded', 'pending_review'])
    for user, exam, started, status, success, graded, submitted in evidence.values_list(
            'identity__user_id', 'exam_id', 'started_at', 'status', 'passed', 'graded_at', 'submitted_at').iterator():
        key = (user, exam_courses[exam])
        completed = seats.get(key)
        if not completed or started < completed:
            continue
        if status == 'graded' and success:
            times = passed.setdefault(key, {})
            earned = graded or submitted or started
            times[exam] = min(times.get(exam, earned), earned)
        else:
            bucket = pending if status == 'pending_review' else failed
            bucket.setdefault(key, set()).add(exam)
    result = {}
    for key, completed in seats.items():
        times = passed.get(key, {})
        missing = required[key[1]] - times.keys()
        if not completed:
            result[key] = ('study', None)
        elif not missing:
            result[key] = ('qualified', max(times.values()))
        elif missing.intersection(pending.get(key, ())):
            result[key] = ('review', None)
        elif missing.intersection(failed.get(key, ())):
            result[key] = ('retake', None)
        else:
            result[key] = ('exam', None)
    return result


def progress_rows(course, rows, policy, reveal_sections, required=()):
    status = qualifications(rows, {exam: course.pk for exam in required})
    people = [row.user_id for row in rows]
    package = course.packages.order_by('-created_at', '-pk').only('pk', 'manifest').first()
    sections = native_modules(course.blocks) + lesson_sections(course) if reveal_sections and not package and course.venue == 'online' else []
    objectives = {}
    if package and reveal_sections:
        states = ScormState.objects.filter(package=package, user_id__in=people)
        activities = package.manifest.get('activities', [])
        if activities:
            # Activity identifiers can repeat across packages. Read only this
            # package's completion evidence, in the manifest's display order.
            complete = set(states.filter(progress=100).values_list('user_id', 'activity'))
            for user in people:
                objectives[user] = [
                    {'title': item['title'], 'completed': (user, item['id']) in complete, 'completed_at': None}
                    for item in activities
                ]
        else:
            objectives = {user: objective_evidence(cmi) for user, cmi in states.values_list('user_id', 'cmi')}
    best = {}
    if policy and policy['exams']:
        attempts = Attempt.objects.filter(status='graded', score__gte=0, score__lte=100,
            identity__user_id__in=people, exam_id__in=[exam['id'] for exam in policy['exams']])
        for item in attempts.values('identity__user_id', 'exam_id').annotate(best=Max('score')):
            best.setdefault(item['identity__user_id'], {})[item['exam_id']] = item['best']
    for row in rows:
        progress = row.progress if row.progress_known else None
        scores = best.get(row.user_id, {})
        score, label = grade(policy, progress, scores)
        modules = objectives.get(row.user_id, []) if package else module_summary(sections, row)
        yield {'person': row.user.display_name or row.user.username, 'username': row.user.username,
               'session': row.session.title if row.session else '', 'progress': progress,
               'completed_at': row.completed_at.isoformat() if row.completed_at else None, 'modules': modules,
               'score': score, 'grade': label, 'scores': scores, 'qualification': status.get((row.user_id, course.pk), (None, None))[0]}


def export(course, rows, policy, required=()):
    columns = ['username', 'person', 'session', 'progress', 'completed_at', 'score', 'grade']
    exam_ids = [item['id'] for item in policy['exams']] if policy else []
    headers = [*columns, 'modules', *[f'exam_{pk}' for pk in exam_ids], *(['qualification'] if required else [])]
    values = ([*[row[key] for key in columns], json.dumps(row['modules'], ensure_ascii=False),
               *[row['scores'].get(pk) for pk in exam_ids], *([row['qualification']] if required else [])] for row in rows)
    response = HttpResponse(csv_bytes(headers, values), content_type='text/csv; charset=utf-8')
    response['Content-Disposition'] = f'attachment; filename="course-{course.pk}-grades.csv"'
    return response


@transaction.atomic
def grade_report(request, pk):
    user = request.user
    personal = request.query_params.get('mine') == '1'
    download = request.query_params.get('csv') == '1'
    write = request.method == 'POST'
    course = get_object_or_404(Course.objects.select_for_update() if write else Course.objects, pk=pk)
    roster = course.enrollments.filter(status='approved')
    if personal:
        roster = roster.filter(user=user)
        if download or write or not released(course) or not roster.exists():
            raise PermissionDenied()
    elif not manages_course(user, course) or not has_results(user):
        raise PermissionDenied()
    links = list(course.assessment_links.select_related('exam'))
    required = {link.exam_id for link in links if link.release == 'required' and link.exam.published}
    exams = {link.exam_id: link.exam for link in links}
    if not personal and any(not sees_results(user, exam) for exam in exams.values()):
        raise PermissionDenied(translate('Viewing grades requires results access to every linked exam.'))
    if write:
        form = EditPolicy(data=request.data, context={'exams': set(exams)})
        form.is_valid(raise_exception=True)
        if form.validated_data['revision'] != course.grade_revision:
            return Response({'detail': translate('The grading policy changed. Reload before saving.')}, status=409)
        policy = form.validated_data['policy'] or {}
        if policy != course.grade_policy:
            course.grade_policy = policy
            course.grade_revision += 1
            course.save(update_fields=['grade_policy', 'grade_revision'])
            audit(user, 'course.grade_policy', course.pk, {'revision': course.grade_revision})
    # Visibility and the returned qualification must both see the completed session.
    if course.venue == 'onsite':
        complete_ended_sessions(roster.filter(session__course_id=course.pk))
    policy = course.grade_policy or None
    weighted = {item['id'] for item in policy['exams']} if policy else set()
    stale = bool(weighted - set(exams))
    reveal_sections = True
    if personal:
        from .material_timing import lessons_state
        reveal_sections = lessons_state(course, user) == 'open'
        if policy and policy['visible'] and not stale:
            audience = exam_audience_sets(user, refresh_completion=False)
            if any(not exams[key].published or not visible_exam(exams[key], user, audience) for key in weighted):
                policy = None
        else:
            policy = None
        exams = {key: exam for key, exam in exams.items() if policy and key in weighted}
        stale = False
    roster = roster.select_related('session', 'user').order_by('user_id')
    count = roster.count()
    try:
        page = min(max(int(request.query_params.get('page', '1')), 1), max(1, (count + 24) // 25))
    except ValueError:
        raise ValidationError(translate('Invalid page number.'))
    batch = roster if download else roster[(page-1)*25:page*25]
    rows = progress_rows(course, batch, None if stale else policy, reveal_sections, required)
    if download:
        return export(course, rows, None if stale else policy, required)
    return Response({'policy': policy, 'revision': 0 if personal else course.grade_revision, 'stale': stale,
                     'exams': [{'id': exam.pk, 'title': exam.title, 'published': exam.published} for exam in exams.values()],
                     'rows': list(rows), 'page': page, 'count': count})

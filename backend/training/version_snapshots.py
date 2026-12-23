"""Version-1 snapshot format, shared with migration 0037.

Keep this format stable: add a new format function for future schema changes.
Snapshots are private evidence, not an API representation. URLs and storage /
launch capabilities are represented by hashes, never copied into the evidence.
Media entries preserve identifiers and metadata, not copies of the media bytes;
this history does not provide a complete content restore facility.
"""
import hashlib
import json
import re

from django.core.serializers.json import DjangoJSONEncoder


def digest(value):
    return hashlib.sha256(json.dumps(value, cls=DjangoJSONEncoder, sort_keys=True,
                                    separators=(',', ':'), ensure_ascii=False).encode()).hexdigest()


def safe_content(value):
    if isinstance(value, str):
        return re.sub(r'https?://[^\s<>"\)]+', lambda match: '[url-sha256:' + digest(match.group()) + ']', value)
    if isinstance(value, list):
        return [safe_content(item) for item in value]
    if isinstance(value, dict):
        return {key: safe_content(item) for key, item in value.items()}
    return value


def fields(row, names):
    return {name: safe_content(getattr(row, name)) for name in names.split()}


def exam_snapshot_v1(exam):
    data = fields(exam, 'title description style duration_minutes max_attempts retry_interval_minutes '
                  'attempt_reset_minutes allow_skip allow_response_review pass_score published audience '
                  'allowed_departments starts_at ends_at shuffle_questions shuffle_options questions_per_attempt')
    data.update(schema=1, allowed_users=list(exam.allowed_users.order_by('pk').values_list('pk', flat=True)),
                allowed_groups=list(exam.allowed_groups.order_by('pk').values_list('pk', flat=True)))
    if getattr(exam, 'seb_revision', 0):
        data['seb_mode'] = exam.seb_mode
        data['seb_revision'] = exam.seb_revision
    if getattr(exam, 'practice', None):
        data['practice'] = safe_content(exam.practice)
    if getattr(exam, 'question_pools', None):
        data['question_pools'] = safe_content(exam.question_pools)
    data['questions'] = []
    # Question PKs are replaced by the editor even on a no-op save. Content and
    # order identify a definition; attempt snapshots retain the actual PKs.
    for question in exam.questions.select_related('figure').defer('figure__data').order_by('position', 'id'):
        item = fields(question, 'description type options solution answer_tolerances answer_matching '
                      'figure_alt figure_caption grading_guide points')
        # Keep the exact JSON and digest of legacy integer-weighted definitions.
        if item['points'] == int(item['points']):
            item['points'] = int(item['points'])
        if getattr(question, 'partial_grading', False):
            item['partial_grading'] = True
        # Historical models used by the version baseline predate explanations.
        if getattr(question, 'explanation', ''):
            item['explanation'] = question.explanation
        if getattr(question, 'allow_file_upload', False):
            item['allow_file_upload'] = True
        if getattr(question, 'attachments', None):
            item['attachments'] = question.attachments
        if getattr(question, 'pool', ''):
            item['pool'] = question.pool
        item['figure'] = fields(question.figure, 'sha256 content_type width height size') if question.figure else None
        data['questions'].append(item)
    return json.loads(json.dumps(data, cls=DjangoJSONEncoder))


def course_snapshot_v1(course):
    data = fields(course, 'title description category cover duration_minutes published requires_approval '
                  'release_at delivery_mode venue content_timing reminders blocks')
    data['schema'] = 1
    data['sessions'] = []
    for session in course.sessions.order_by('starts_at', 'id'):
        item = fields(session, 'id title registration_opens_at registration_closes_at starts_at ends_at '
                      'capacity cancelled location time_zone')
        item['meeting_url_hash'] = digest(session.meeting_url) if session.meeting_url else None
        data['sessions'].append(item)
    data['materials'] = []
    for material in course.materials.order_by('position', 'id'):
        item = fields(material, 'id title position filename size timing access')
        item['file_key_hash'] = digest(material.file_key) if material.file_key else None
        item['url_hash'] = digest(material.url) if material.url else None
        data['materials'].append(item)
    data['packages'] = [fields(package, 'id title version has_source')
                        for package in course.packages.order_by('created_at', 'id')]
    # Course and exam definitions have independent version sequences. A linked
    # quiz is identified here; its exact paper is bound separately at exam start.
    data['assessments'] = [fields(link, 'exam_id release allow_before_session_end')
                           for link in course.assessment_links.order_by('exam_id')]
    return json.loads(json.dumps(data, cls=DjangoJSONEncoder))


def course_snapshot_v2(course):
    data = course_snapshot_v1(course)
    policy = fields(course, 'hidden enrollment_opens_at enrollment_closes_at prerequisite_id require_exam_pass')
    # A no-op save of an existing unrestricted definition must not create a new version.
    if any(policy.values()):
        data.update(schema=2, admission=json.loads(json.dumps(policy, cls=DjangoJSONEncoder)))
    if course.grade_policy:
        data.update(schema=3, grade_policy=course.grade_policy)
    return data

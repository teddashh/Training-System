"""Offline native definitions. Archive slots are one-based and never database IDs."""
import hashlib
import html
import json
import re
import shutil
import stat
import struct
import tempfile
import uuid
import zipfile
import zlib
from contextlib import ExitStack, contextmanager
from pathlib import Path

from django.conf import settings
from django.core import signing
from django.core.files.uploadedfile import UploadedFile
from django.db import transaction
from django.http import FileResponse, HttpResponse
from django.shortcuts import get_object_or_404
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.response import Response

from .access import has_courses, manages_course, manages_exam, scope_q
from .assessments import attach_quiz, require_release
from .course_grades import native_modules
from .duplication import copied_files, values
from .i18n import translate
from .lessons import LessonInput, validate_references
from .material_timing import phase
from .material_uploads import require_video
from .materials import TYPES, MaterialInput, inspect_file
from .models import Course, CourseAssessment, CourseLesson, CourseMaterial, Exam
from .serializers import CourseSerializer
from .services import audit
from .versioning import capture_course_version

MAX_BYTES = 100 * 1024 * 1024
MAX_TEXT = 4 * 1024 * 1024
FORMAT = 'native-course/1'
COURSE_FIELDS = ('title', 'description', 'category', 'duration_minutes', 'delivery_mode', 'cover', 'blocks')
EXTENSIONS = {*TYPES, '.mp4'}


def invalid():
    return ValidationError(translate('Check the course format, file names, sizes and references.'))


def filename(name):
    if (not isinstance(name, str) or not name or len(name) > 255 or name != name.strip()
            or re.search(r'[\\/:*?"<>|\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]', name)
            or name.startswith('.') or Path(name).suffix.lower() not in EXTENSIONS):
        raise invalid()
    return Path(name).suffix.lower()


def markdown(data, *, files=False):
    # Only generated local paths become links. Keep even multiline author text inert.
    def text(value):
        return re.sub(r'[^\w \u0080-\U0010ffff]', lambda m: f'&#{ord(m[0])};', value)

    course = data['course']
    lines = ['# ' + text(course['title']), text(course['description'])]
    if not course['description'] and course['blocks'] and course['blocks'][0]['type'] == 'text':
        lines.append('---')
    for block in course['blocks']:
        prefix = {'heading': '## ', 'text': '', 'callout': '> '}[block['type']]
        lines.append(prefix + text(block['text']))
    module = None
    for lesson in data['lessons']:
        if lesson['module'] != module:
            module = lesson['module']
            lines.append('### ' + text(module))
        lines.extend(['#### ' + text(lesson['title']), text(lesson['body'])])
        if files:
            for slot in [lesson['video'], *lesson['resources']]:
                if slot:
                    lines.append(f'- {slot}. ' + text(data['materials'][slot - 1]['title']))
            for marker in lesson['markers']:
                lines.append(f"- {marker['at']}s · " + text(marker['title']))
            if lesson['exam']:
                lines.append('- ' + text(data['exams'][lesson['exam'] - 1]['title']))
    if files and data['materials']:
        lines.append('---')
        for slot, material in enumerate(data['materials'], start=1):
            label = text(material['title'])
            if material.get('filename'):
                path = f"files/{slot}" + filename(material['filename'])
                label = f'[{label}]({path})'
            else:
                label += ' · ' + text(material['url'])
            lines.append(f'{slot}. {label}')
    content = '\n\n'.join(line for line in lines if line).encode()
    if len(content) > MAX_TEXT:
        raise invalid()
    return content


def definition(course, user):
    if not manages_course(user, course):
        raise PermissionDenied()
    if course.venue != 'online' or course.packages.exists():
        raise invalid()
    if course.hidden or course.content_timing != 'always' or phase(course, user=user) == 'during':
        raise PermissionDenied(translate('Restricted training cannot be exported.'))
    exams = {e.pk: e for e in Exam.objects.select_for_update(no_key=True).filter(
        assessment_links__course=course).order_by('pk')}
    if any(not manages_exam(user, e) for e in exams.values()):
        raise PermissionDenied()
    links = list(course.assessment_links.all())
    rows = list(course.materials.all())
    lessons = list(course.lessons.prefetch_related('resources'))
    if len(rows) > 100 or len(links) > 100 or len(lessons) > 500:
        raise invalid()
    if any(row.timing != 'always' or row.access != 'download' for row in rows):
        raise PermissionDenied(translate('Restricted training cannot be exported.'))
    exam_slots = {link.exam_id: i for i, link in enumerate(links, 1)}
    material_slots = {row.pk: i for i, row in enumerate(rows, 1)}
    sections = {section['id'] for section in native_modules(course.blocks)}
    data = {
        'format': FORMAT,
        'course': values(course, COURSE_FIELDS),
        'exams': [{'title': exams[link.exam_id].title, **values(link, ('release', 'allow_before_session_end'))}
                  for link in links],
        'materials': [values(row, ('title', 'filename', 'url')) for row in rows],
        'lessons': [{
            **values(lesson, ('module', 'title', 'body', 'markers')),
            # The reader already hides detached exams and removed sections.
            'section': lesson.section if lesson.section in sections else '',
            'exam': exam_slots.get(lesson.exam_id),
            'video': material_slots[lesson.video_id] if lesson.video_id else None,
            'resources': sorted(material_slots[m.pk] for m in lesson.resources.all()),
        } for lesson in lessons],
    }
    # Older block editors accepted arbitrary JSON alongside the actual text.
    data['course']['blocks'] = [{k: block[k] for k in ('type', 'text', 'source_page') if k in block}
                                for block in course.blocks]
    return data, rows


def write_archive(output, data, rows):
    raw = json.dumps(data, ensure_ascii=False).encode()
    readme = markdown(data, files=True)
    if len(raw) > MAX_TEXT or len(raw) + len(readme) + sum(row.size for row in rows) > MAX_BYTES:
        raise invalid()
    with zipfile.ZipFile(output, 'w') as archive:
        archive.writestr('README.md', readme)
        archive.writestr('course.json', raw)
        for slot, row in enumerate(rows, 1):
            if not row.file_key:
                if not row.url or row.filename:
                    raise invalid()
                continue
            suffix = filename(row.filename)
            if filename(row.file_key) != suffix or row.url:
                raise invalid()
            path = Path(settings.MEDIA_ROOT) / 'materials' / row.file_key
            if path.is_symlink() or not path.is_file() or path.stat().st_size != row.size:
                raise invalid()
            with archive.open(f'files/{slot}{suffix}', 'w') as dest, path.open('rb') as src:
                shutil.copyfileobj(src, dest, length=128 * 1024)
    if output.tell() > MAX_BYTES:
        raise invalid()
    output.seek(0)


def export_course(request, pk):
    kind = request.query_params.get('kind', 'zip')
    with ExitStack() as stack:
        with transaction.atomic():
            course = get_object_or_404(Course.objects.select_for_update(), pk=pk)
            data, rows = definition(course, request.user)
            if kind == 'markdown':
                response = HttpResponse(markdown(data), content_type='text/markdown; charset=utf-8')
                response['Content-Disposition'] = f'attachment; filename="course-{course.pk}.md"'
            elif kind == 'zip':
                output = stack.enter_context(tempfile.SpooledTemporaryFile(max_size=MAX_TEXT))
                try:
                    write_archive(output, data, rows)
                except OSError:
                    raise invalid() from None
                response = FileResponse(output, as_attachment=True, filename=f'course-{course.pk}.zip')
            else:
                raise invalid()
            response['X-Content-Type-Options'] = 'nosniff'
            audit(request.user, 'course.exported', course.pk, {'format': kind})
        stack.pop_all()  # The response now owns the stream.
        return response


def read_markdown(upload):
    """Parse a small line-oriented subset. No rendered HTML, URLs or includes."""
    if upload.size > MAX_TEXT:
        raise invalid()
    lines = upload.read().decode('utf-8-sig').splitlines()
    if not lines or not lines[0].startswith('# '):
        raise invalid()
    course = {'title': html.unescape(lines[0][2:].strip()), 'description': '', 'blocks': []}
    blocks, lessons = course['blocks'], []
    module, awaiting_title = '', False
    in_description = True
    for line in lines[1:]:
        if line == '---' and not module:
            in_description = False
        elif line.startswith('### '):
            if awaiting_title:
                raise invalid()
            module = html.unescape(line[4:].strip())
            if not module:
                raise invalid()
            awaiting_title = True
        elif line.startswith('#### '):
            if not module:
                raise invalid()
            awaiting_title = False
            lessons.append({'module': module, 'title': html.unescape(line[5:].strip()), 'body': ''})
        elif line.strip():
            value = html.unescape(line)
            if module:
                if awaiting_title:
                    raise invalid()
                lesson = lessons[-1]
                lesson['body'] = (lesson['body'] + '\n' + value).strip()
            elif line.startswith('## '):
                blocks.append({'type': 'heading', 'text': value[3:]})
            elif line.startswith('> '):
                blocks.append({'type': 'callout', 'text': value[2:]})
            elif in_description and not blocks and not course['description']:
                course['description'] = value
            else:
                blocks.append({'type': 'text', 'text': value})
        if len(blocks) > 100 or len(lessons) > 500 or (lessons and len(lessons[-1]['body']) > 20000):
            raise invalid()
    if awaiting_title:
        raise invalid()
    return {'format': FORMAT, 'course': course, 'lessons': lessons, 'materials': [], 'exams': []}


def check_directory(stream, *, count, size):
    # Bound the central directory *before* ZipFile allocates an object per entry.
    # No multi-disk, ZIP64, archive comment or prepended self-extractor.
    stream.seek(-22, 2)
    end = stream.tell()
    signature, disk, start, here, total, length, offset, comment = struct.unpack('<4s4H2IH', stream.read(22))
    if (signature != b'PK\x05\x06' or disk or start or here != total or comment
            or not 0 < total <= count or length > size or offset + length != end):
        raise invalid()
    if end >= 20:
        stream.seek(end - 20)
        if stream.read(4) == b'PK\x06\x07':
            raise invalid()
    stream.seek(0)
    if stream.read(4) != b'PK\x03\x04':
        raise invalid()
    stream.seek(0)


def unique_object(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise invalid()
    return obj


@contextmanager
def read_zip(upload):
    check_directory(upload, count=102, size=65536)
    with ExitStack() as stack, zipfile.ZipFile(upload) as archive:
        entries = archive.infolist()
        names = set(archive.namelist())
        if (len(names) != len(entries) or len(names) > 102 or not {'course.json', 'README.md'} <= names
                or sum(item.file_size for item in entries) > MAX_BYTES):
            raise invalid()
        for item in entries:
            if (item.flag_bits & 1 or item.orig_filename != item.filename
                    or item.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)
                    or stat.S_IFMT(item.external_attr >> 16) not in (0, stat.S_IFREG)
                    or item.file_size > 100 * item.compress_size or item.file_size <= 0
                    or item.filename in ('course.json', 'README.md') and item.file_size > MAX_TEXT):
                raise invalid()
        # Bound actual decompression too, even with a forged uncompressed size.
        with archive.open('README.md') as readme, archive.open('course.json') as manifest:
            readme.read(MAX_TEXT + 1).decode('utf-8')  # Check CRC, never render the enclosed document.
            data = json.loads(manifest.read(MAX_TEXT + 1).decode('utf-8'), object_pairs_hook=unique_object)
        if not isinstance(data, dict) or not isinstance(data.get('materials'), list) or len(data['materials']) > 100:
            raise invalid()
        names -= {'course.json', 'README.md'}
        files = {}
        for slot, row in enumerate(data['materials'], 1):
            if not isinstance(row, dict) or set(row) != {'title', 'filename', 'url'}:
                raise invalid()
            if row['filename'] == '':
                if not row['url']:
                    raise invalid()
                continue
            ext = filename(row['filename'])
            path = f'files/{slot}{ext}'
            if row['url'] or path not in names:
                raise invalid()
            names.remove(path)
            temp = stack.enter_context(tempfile.SpooledTemporaryFile(max_size=128 * 1024))
            with archive.open(path) as src:
                shutil.copyfileobj(src, temp, length=128 * 1024)
            size = temp.tell()
            temp.seek(0)
            if size != archive.getinfo(path).file_size:
                raise invalid()
            if ext == '.mp4':
                require_video()
                if temp.read(8)[4:] != b'ftyp':
                    raise invalid()
            else:
                if ext in ('.docx', '.xlsx', '.pptx'):
                    check_directory(temp, count=16000, size=2 * 1024 * 1024)
                inspect_file(UploadedFile(temp, name=row['filename'], size=size))
            temp.seek(0)
            files[slot] = temp, size
        if names:
            raise invalid()
        yield data, files


def check_values(value, depth=0):
    if depth > 8 or isinstance(value, float):
        raise invalid()
    if isinstance(value, str):
        if '\x00' in value:
            raise invalid()
        value.encode('utf-8')  # Reject lone surrogates before database writes.
    elif isinstance(value, (dict, list)):
        for item in value.values() if isinstance(value, dict) else value:
            check_values(item, depth + 1)


def validate_definition(data, request):
    if (set(data) != {'format', 'course', 'materials', 'exams', 'lessons'} or data['format'] != FORMAT
            or not isinstance(data['course'], dict) or data['course'].keys() - set(COURSE_FIELDS)
            or not isinstance(data['exams'], list) or len(data['exams']) > 100
            or not isinstance(data['lessons'], list) or len(data['lessons']) > 500):
        raise invalid()
    check_values(data)
    form = CourseSerializer(data=data['course'], context={'request': request})
    form.is_valid(raise_exception=True)
    course = Course(**form.validated_data)
    if any(block.keys() - {'type', 'text', 'source_page'} for block in course.blocks):
        raise invalid()
    sections = {m['id'] for m in native_modules(course.blocks)}
    materials = {}
    for slot, raw in enumerate(data['materials'], 1):
        item = MaterialInput(data=raw)
        item.is_valid(raise_exception=True)
        materials[slot] = CourseMaterial(filename=raw['filename'], file_key=raw['filename'], **item.validated_data)
    exams = {}
    for slot, row in enumerate(data['exams'], 1):
        if (not isinstance(row, dict) or set(row) != {'title', 'release', 'allow_before_session_end'}
                or not isinstance(row['title'], str) or not 0 < len(row['title']) <= 200
                or not isinstance(row['release'], str) or row['release'] not in dict(CourseAssessment.RELEASES)
                or type(row['allow_before_session_end']) is not bool):
            raise invalid()
        require_release(course, row['release'])
        exams[slot] = row
    lessons = []
    lesson_form = LessonInput()
    for raw in data['lessons']:
        if not isinstance(raw, dict) or raw.keys() - {'module', 'title', 'body', 'section', 'markers', 'resources', 'video', 'exam'}:
            raise invalid()
        if (not isinstance(raw.get('markers', []), list) or len(raw.get('markers', [])) > 100
                or any(not isinstance(m, dict) or m.keys() - {'at', 'title', 'question', 'choices', 'answer'}
                       for m in raw.get('markers', []))):
            raise invalid()
        lesson = lesson_form.to_internal_value(raw)
        lessons.append(validate_references(lesson, materials, exams, sections))
    return course, materials, exams, lessons


def restore_definition(definition, files, mapping, user):
    course, materials, exams, lessons = definition
    if (not isinstance(mapping, list) or len(mapping) != len(exams)
            or any(pk is not None and (type(pk) is not int or not 0 < pk <= 2**63-1) for pk in mapping)):
        raise invalid()
    ids = [pk for pk in mapping if pk is not None]
    with copied_files() as written, transaction.atomic():
        course.owner = user
        course.published = False
        course.save()
        existing = {e.pk: e for e in Exam.objects.select_for_update(no_key=True).filter(
            scope_q(user, 'exams'), pk__in=ids).order_by('pk')}
        if len(existing) != len(ids):
            raise invalid()
        for slot, row in exams.items():
            pk = mapping[slot - 1]
            if pk:
                attach_quiz(user, course, existing[pk], release=row['release'],
                            allow_before_session_end=row['allow_before_session_end'])
        for slot, material in materials.items():
            if slot in files:
                source, material.size = files[slot]
                material.file_key = uuid.uuid4().hex + filename(material.filename)
                path = Path(settings.MEDIA_ROOT) / 'materials' / material.file_key
                path.parent.mkdir(parents=True, exist_ok=True)
                with path.open('xb') as dest:
                    written.append(path)
                    shutil.copyfileobj(source, dest, length=128 * 1024)
            material.course = course
            material.position = slot - 1
            material.created_by = user
            material.save()
        for i, lesson in enumerate(lessons):
            if lesson['video_id']:
                lesson['video_id'] = materials[lesson['video_id']].pk
            if lesson['exam_id']:
                lesson['exam_id'] = mapping[lesson['exam_id'] - 1]
            resources = lesson.pop('resources')
            row = CourseLesson.objects.create(course=course, position=i, **lesson)
            row.resources.set([materials[slot] for slot in resources])
        capture_course_version(course, user, baseline=False)
        audit(user, 'course.imported', course.pk, {'lessons': len(lessons), 'files': len(files), 'exams': len(ids)})
        return Response({'id': course.pk, 'title': course.title}, status=201)


def restore_course(request):
    user = request.user
    if not has_courses(user):
        raise PermissionDenied()
    if set(request.FILES) != {'file'} or len(request.FILES.getlist('file')) != 1:
        raise invalid()
    upload = request.FILES['file']
    ext = Path(upload.name).suffix.lower()
    if (ext not in ('.zip', '.md') or not 0 < upload.size <= MAX_BYTES
            or upload.name.startswith('.') or re.search(r'[\\/:*?"<>|\x00-\x1f\x7f]', upload.name)):
        raise invalid()
    digest = hashlib.sha256()
    for chunk in upload.chunks():
        digest.update(chunk)
    upload.seek(0)
    proof = f'{user.pk}:{ext}:{digest.hexdigest()}'
    signer = signing.TimestampSigner(salt='training.course-preview.v1')
    with ExitStack() as stack:
        try:
            data, files = stack.enter_context(read_zip(upload)) if ext == '.zip' else (read_markdown(upload), {})
            definition = validate_definition(data, request)
            if 'preview' in request.data:
                if signer.unsign(request.data['preview'], max_age=1200) != proof:
                    raise invalid()
                mapping = json.loads(request.data.get('mapping', ''))
        except (ValueError, TypeError, RecursionError, OverflowError, OSError, EOFError, zipfile.BadZipFile,
                struct.error, zlib.error, signing.BadSignature, NotImplementedError):
            raise invalid() from None
        course, materials, exams, lessons = definition
        if 'preview' not in request.data:
            choices = Exam.objects.filter(scope_q(user, 'exams')).order_by('title', 'pk').values('id', 'title') if exams else []
            return Response({'preview': signer.sign(proof), 'title': course.title, 'blocks': len(course.blocks),
                'lessons': [row['title'] for row in lessons], 'materials': [row.title for row in materials.values()],
                'exams': [row['title'] for row in exams.values()], 'choices': list(choices)})
        try:
            return restore_definition(definition, files, mapping, user)
        except OSError:
            raise invalid() from None

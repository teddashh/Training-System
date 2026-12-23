"""Private scheduled-course materials; filenames never determine storage paths."""
import re
import uuid
import zipfile
from pathlib import Path
from urllib.parse import quote, urlsplit

from django.conf import settings
from django.db import transaction
from django.db.models import Q
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404
from rest_framework import serializers
from rest_framework.decorators import api_view
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.response import Response

from .access import manages_course, supports_materials, views_materials
from .i18n import translate
from .material_timing import effective, phase, state
from .models import MATERIAL_ACCESS, MATERIAL_TIMING, Course, CourseMaterial
from .services import audit

MAX_BYTES = 100 * 1024 * 1024
TYPES = {
    '.pdf': 'application/pdf', '.ppt': 'application/vnd.ms-powerpoint',
    '.pptx': 'application/vnd.openxmlformats-officedocument.presentationml.presentation',
    '.docx': 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
    '.xlsx': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
}


def https_url(value):
    try:
        parts = urlsplit(value)
        valid = parts.scheme == 'https' and parts.hostname and not parts.username and not parts.password
        valid = valid and not any(ord(c) < 33 for c in value) and '\\' not in value
        _ = parts.port  # Access validates the port syntax and range.
    except ValueError:
        valid = False
    if not valid:
        raise ValidationError(translate('Use a valid HTTPS link.'))
    return value


def safe_filename(value):
    value = value.replace('\\', '/').split('/')[-1]
    return re.sub(r'[\x00-\x1f\x7f]', '', value)[:255] or 'material'


def disposition(filename, inline=False):
    return ('inline' if inline else 'attachment') + "; filename=\"material\"; filename*=UTF-8''" + quote(safe_filename(filename), safe='')


def inspect_file(upload):
    ext = Path(upload.name).suffix.lower()
    if ext not in TYPES or not 0 < upload.size <= MAX_BYTES:
        raise ValidationError(translate('Upload a PDF, PPTX, PPT, DOCX or XLSX file up to 100 MB.'))
    signature = upload.read(8)
    valid = (ext == '.pdf' and signature.startswith(b'%PDF-')) or (ext == '.ppt' and signature == b'\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1')
    if ext in ('.pptx', '.docx', '.xlsx') and signature.startswith(b'PK\x03\x04'):
        try:
            with zipfile.ZipFile(upload) as archive:
                names = set(archive.namelist())
                marker = {'.pptx': 'ppt/presentation.xml', '.docx': 'word/document.xml', '.xlsx': 'xl/workbook.xml'}[ext]
                valid = '[Content_Types].xml' in names and marker in names
        except (zipfile.BadZipFile, OSError):
            valid = False
    upload.seek(0)
    if not valid:
        raise ValidationError(translate('The file contents do not match the file type.'))
    return ext


class MaterialInput(serializers.Serializer):
    access = serializers.ChoiceField(choices=MATERIAL_ACCESS, required=False)
    timing = serializers.ChoiceField(choices=MATERIAL_TIMING, required=False)
    title = serializers.CharField(max_length=200)
    url = serializers.URLField(max_length=2000, required=False, allow_blank=True)
    position = serializers.IntegerField(min_value=0, max_value=100000, required=False)

    def validate_url(self, value):
        return https_url(value) if value else value


def is_pdf(row):
    return bool(row.file_key and Path(row.file_key).suffix.lower() == '.pdf')


def is_video(row):
    return bool(row.file_key and Path(row.file_key).suffix.lower() == '.mp4')


def validate_access(access, viewable):
    if access == 'view' and not viewable:
        raise ValidationError({'access': [translate('View only needs a PDF or MP4 file.')]})


def material_data(row, *, manager=True, privileged=None, current_phase='before', override='set', guest=False):
    if privileged is None:
        privileged = manager
    availability = 'open' if privileged else state(effective(row.timing, override), current_phase)
    available = availability == 'open'
    base = settings.APP_BASE_PATH + (f'/api/guest/materials/{row.pk}' if guest else
                                    f'/api/courses/{row.course_id}/materials/{row.pk}')
    data = {'id': row.pk, 'title': row.title, 'position': row.position,
            'kind': 'file' if row.file_key else 'link', 'filename': row.filename, 'size': row.size,
            'access': row.access, 'available': available, 'state': availability,
            'url': row.url if available else '',
            'download_url': base + '/download/' if row.file_key and available and (privileged or row.access == 'download') else '',
            'view_url': base + '/view/' if is_pdf(row) and available and (privileged or row.access == 'view') else ''}
    if is_video(row):
        data['stream_url'] = base + '/stream/' if available else ''
    data['view_status_url'] = base + '/view-status/' if data['view_url'] or data.get('stream_url') else ''
    if manager:
        data.update(timing=row.timing, created_by=row.created_by_id, created_at=row.created_at)
    if guest:
        data['training'] = row.course.title
    return data


def lesson_materials(course):
    return course.materials.filter(
        Q(video_lessons__in=course.lessons.filter(published=True))
        | Q(resource_lessons__in=course.lessons.filter(published=True))).distinct()


def material_rows(course, *, user=None, identity=None, override='set', guest=False):
    manager = not guest and manages_course(user, course)
    rows = list(course.materials.all() if manager or course.delivery_mode == 'scheduled' else lesson_materials(course))
    timings = [effective(row.timing, override) for row in rows]
    # PDF and video access also depend on the manager's own quiz, even when timing is always.
    current = phase(course, identity, user=user,
                    timings=None if manager and any(is_pdf(row) or is_video(row) for row in rows) else timings)
    privileged = manager and current != 'during'
    data = [material_data(row, manager=manager, privileged=privileged, current_phase=current,
                          override=override, guest=guest) for row in rows]
    return [row for row in data if manager or row['state'] != 'closed']


@api_view(['GET', 'POST', 'PATCH', 'DELETE'])
@transaction.atomic
def materials(request, course_id, material_id=None):
    course = get_object_or_404(Course.objects.select_for_update() if request.method != 'GET' else Course.objects.all(), pk=course_id)
    if request.method == 'GET':
        if not views_materials(request.user, course):
            raise PermissionDenied()
        data = material_rows(course, user=request.user)
        if material_id:
            data = next((item for item in data if item['id'] == material_id), None)
            if data is None:
                raise Http404
        return Response(data, headers={'Cache-Control': 'private, no-store'})
    if not manages_course(request.user, course):
        raise PermissionDenied()
    if not supports_materials(course):
        raise ValidationError(translate('Materials require scheduled sessions.'))
    if (material_id and request.method == 'POST') or (not material_id and request.method in ('PATCH', 'DELETE')):
        raise ValidationError(translate('Choose a valid material.'))
    row = get_object_or_404(CourseMaterial, pk=material_id, course=course) if material_id else None
    if request.method == 'DELETE':
        if row.video_lessons.exists() or row.resource_lessons.exists():
            raise ValidationError(translate('Remove this material from its lessons before deleting it.'))
        key, pk = row.file_key, row.pk
        row.delete()
        if key:
            transaction.on_commit(lambda: (Path(settings.MEDIA_ROOT) / 'materials' / key).unlink(missing_ok=True))
        audit(request.user, 'course.material_deleted', pk, {'course': course.pk})
        return Response(status=204)
    if not row and 'order' in request.data:
        order = request.data['order']
        items = list(course.materials.all())
        if (not isinstance(order, list) or any(type(pk) is not int for pk in order)
                or len(order) != len(items) or set(order) != {item.pk for item in items}):
            raise ValidationError(translate('Refresh materials before reordering.'))
        positions = {pk: index for index, pk in enumerate(order)}
        for item in items:
            item.position = positions[item.pk]
        CourseMaterial.objects.bulk_update(items, ['position'])
        audit(request.user, 'course.materials_reordered', course.pk, {'count': len(items)})
        return Response([material_data(item) for item in sorted(items, key=lambda item: item.position)])
    form = MaterialInput(data=request.data, partial=bool(row))
    form.is_valid(raise_exception=True)
    data = form.validated_data
    if len(request.FILES.getlist('file')) > 1:
        raise ValidationError(translate('Provide either one file or one HTTPS link.'))
    upload = request.FILES.get('file')
    token = request.data.get('upload')
    if row:
        if upload or 'url' in data or 'upload' in request.data:
            raise ValidationError(translate('Delete the material and add a new one to replace its file or link.'))
        validate_access(data.get('access', row.access), is_pdf(row) or is_video(row))
        changed = [key for key, value in data.items() if getattr(row, key) != value]
        for key, value in data.items():
            setattr(row, key, value)
        row.save()
    else:
        if (sum((bool(upload), bool(data.get('url')), bool(token))) != 1
                or 'upload' in request.data and ('file' in request.FILES or 'url' in request.data)):
            message = ('Provide one file, one HTTPS link or one video upload.' if 'upload' in request.data
                       else 'Provide either one file or one HTTPS link.')
            raise ValidationError(translate(message))
        if upload and Path(upload.name).suffix.lower() == '.mp4':
            inspect_file(upload)  # This field takes documents; a video arrives in parts.
        validate_access(data.get('access', 'download'), bool(token or upload and Path(upload.name).suffix.lower() == '.pdf'))
        if 'position' not in data:
            last = course.materials.order_by('-position').first()
            data['position'] = last.position + 1 if last else 0
        row = CourseMaterial(course=course, created_by=request.user, **data)
        path = None
        try:
            if token:
                from .material_uploads import finish_upload
                path = finish_upload(token, row, request.user)
            elif upload:
                ext = inspect_file(upload)
                row.file_key = uuid.uuid4().hex + ext
                row.filename, row.size = safe_filename(upload.name), upload.size
                path = Path(settings.MEDIA_ROOT) / 'materials' / row.file_key
                path.parent.mkdir(parents=True, exist_ok=True)
                with path.open('xb') as output:
                    size = 0
                    for chunk in upload.chunks():
                        size += len(chunk)
                        if size > MAX_BYTES:
                            raise ValidationError(translate('Upload a PDF, PPTX, PPT, DOCX or XLSX file up to 100 MB.'))
                        output.write(chunk)
            row.save()
            audit(request.user, 'course.material_created', row.pk, {'course': course.pk})
        except Exception:
            if path:
                path.unlink(missing_ok=True)
            raise
    if material_id:
        audit(request.user, 'course.material_updated', row.pk, {'course': course.pk, 'fields': changed})
    return Response(material_data(row), status=200 if material_id else 201)


def check_availability(row, *, user=None, identity=None, override='set'):
    timing = effective(row.timing, override)
    manager = user is not None and manages_course(user, row.course)
    current = phase(row.course, identity, user=user, timings=None if manager and (is_pdf(row) or is_video(row)) else [timing])
    privileged = manager and current != 'during'
    if not privileged and state(timing, current) != 'open':
        raise PermissionDenied(translate('This material is not available now.'))
    return privileged


def file_response(request, row, *, viewer=False, check_only=False, stream=False,
                  user=None, identity=None, override='set'):
    if (stream and not is_video(row)) or (viewer and not (is_pdf(row) or check_only and is_video(row))):
        raise Http404
    privileged = check_availability(row, user=user, identity=identity, override=override)
    if stream:
        if (row.access == 'view' and not privileged and request.headers.get('Sec-Fetch-Dest') is not None
                and request.headers['Sec-Fetch-Dest'] != 'video'):
            raise PermissionDenied(translate('This material is view only.'))
    elif viewer:
        if request.headers.get('X-Material-Viewer') != '1':
            raise PermissionDenied()
    elif row.access == 'view' and not privileged:
        raise PermissionDenied(translate('This material is view only.'))
    if not row.file_key:
        raise ValidationError(translate('This material is a link.'))
    path = Path(settings.MEDIA_ROOT) / 'materials' / row.file_key
    if not path.is_file():
        raise Http404
    if check_only:
        response = Response(status=204)
        response['Cache-Control'] = 'private, no-store'
        return response
    if is_video(row):
        from .material_video import video_response
        return video_response(request, row, path, stream=stream)
    ext = Path(row.file_key).suffix
    response = FileResponse(path.open('rb'), content_type=TYPES[ext])
    response['Content-Disposition'] = 'inline; filename="material.pdf"' if viewer else disposition(row.filename, inline=ext == '.pdf')
    response['X-Content-Type-Options'] = 'nosniff'
    response['Cache-Control'] = 'private, no-store'
    return response


def account_file(request, course_id, material_id, *, viewer=False, check_only=False, stream=False):
    row = get_object_or_404(CourseMaterial.objects.select_related('course'), pk=material_id, course_id=course_id)
    if not views_materials(request.user, row.course):
        raise PermissionDenied()
    if (row.course.delivery_mode != 'scheduled' and not manages_course(request.user, row.course)
            and not lesson_materials(row.course).filter(pk=row.pk).exists()):
        raise PermissionDenied()
    return file_response(request, row, user=request.user, viewer=viewer, check_only=check_only, stream=stream)


@api_view(['GET'])
def download_material(request, course_id, material_id):
    return account_file(request, course_id, material_id)


@api_view(['GET'])
def view_material(request, course_id, material_id):
    return account_file(request, course_id, material_id, viewer=True)


@api_view(['GET'])
def view_status_material(request, course_id, material_id):
    return account_file(request, course_id, material_id, viewer=True, check_only=True)


@api_view(['GET'])
def stream_material(request, course_id, material_id):
    return account_file(request, course_id, material_id, stream=True)

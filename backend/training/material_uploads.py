"""Signed, resumable video uploads on the media filesystem; no database state."""
import fcntl
import os
import re
import shutil
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

from django.conf import settings
from django.core import signing
from django.shortcuts import get_object_or_404
from rest_framework import serializers
from rest_framework.decorators import api_view
from rest_framework.exceptions import APIException, PermissionDenied, ValidationError
from rest_framework.response import Response

from .access import manages_course, supports_materials
from .i18n import translate
from .models import Course
from .runtime_settings import option

MAX_VIDEO_BYTES = 2000 * 1024 * 1024
UPLOAD_AGE = 24 * 60 * 60
UPLOAD_SALT = 'training.material-video-upload.v1'


class UploadOffset(APIException):
    status_code = 409

    def __init__(self, offset):
        # APIException's normal coercion turns integers into strings.
        self.detail = {'offset': offset}


def invalid_upload():
    return ValidationError(translate('This upload is invalid or has expired. Start the upload again.'))


def upload_data(token, course_id, user_id):
    try:
        data = signing.loads(token, salt=UPLOAD_SALT, max_age=UPLOAD_AGE)
        if (not isinstance(data, dict) or data.get('course') != course_id or data.get('user') != user_id
                or not re.fullmatch(r'[0-9a-f]{32}', data.get('key', ''))
                or type(data.get('size')) is not int or not 0 < data['size'] <= MAX_VIDEO_BYTES
                or not isinstance(data.get('filename'), str)
                or Path(data['filename']).suffix.lower() != '.mp4'):
            raise ValueError
        return data
    except (signing.BadSignature, TypeError, ValueError):
        raise invalid_upload() from None


def partial_path(data):
    return Path(settings.MEDIA_ROOT) / 'materials' / 'uploads' / (data['key'] + '.part')


@contextmanager
def locked_partial(data, *, missing_ok=False):
    path = partial_path(data)
    try:
        output = path.open('r+b')
    except FileNotFoundError:
        if missing_ok:
            yield None
            return
        raise invalid_upload() from None
    with output:
        fcntl.flock(output, fcntl.LOCK_EX)
        # A concurrent finish/cancel may have removed the name while we waited.
        if not path.exists() or path.stat().st_ino != os.fstat(output.fileno()).st_ino:
            if missing_ok:
                yield None
                return
            raise invalid_upload()
        yield output


def upload_directory():
    root = Path(settings.MEDIA_ROOT)
    for directory in (root, root / 'materials', root / 'materials' / 'uploads'):
        directory.mkdir(parents=True, exist_ok=True)
        directory.chmod(0o755)
    return root / 'materials' / 'uploads'


def remove_abandoned(directory):
    cutoff = time.time() - UPLOAD_AGE
    for path in directory.glob('*.part'):
        try:
            with path.open('r+b') as output:
                try:
                    fcntl.flock(output, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    continue
                if os.fstat(output.fileno()).st_mtime < cutoff:
                    path.unlink(missing_ok=True)
        except FileNotFoundError:
            pass


def require_video():
    if not option('video_materials'):
        raise ValidationError(translate('Upload a PDF, PPTX, PPT, DOCX or XLSX file up to 100 MB.'))


def manager_course(request, course_id):
    # Parts must never take the course row lock used by material creation.
    course = get_object_or_404(Course, pk=course_id)
    if not manages_course(request.user, course):
        raise PermissionDenied()
    if not supports_materials(course):
        raise ValidationError(translate('Materials require scheduled sessions.'))
    return course


class UploadStart(serializers.Serializer):
    filename = serializers.CharField(max_length=255)
    size = serializers.IntegerField()

    def validate(self, data):
        if Path(data['filename']).suffix.lower() != '.mp4' or not 0 < data['size'] <= MAX_VIDEO_BYTES:
            raise ValidationError(translate('Upload an MP4 file up to 2 GB.'))
        return data


@api_view(['POST', 'DELETE'])
def uploads(request, course_id):
    manager_course(request, course_id)
    if request.method == 'DELETE':
        data = upload_data(request.data.get('upload'), course_id, request.user.pk)
        with locked_partial(data, missing_ok=True):
            partial_path(data).unlink(missing_ok=True)
        return Response(status=204)
    require_video()
    form = UploadStart(data=request.data)
    form.is_valid(raise_exception=True)
    directory = upload_directory()
    remove_abandoned(directory)
    if shutil.disk_usage(settings.MEDIA_ROOT).free - form.validated_data['size'] < settings.MATERIAL_STORAGE_RESERVE_BYTES:
        raise ValidationError(translate('There is not enough storage for this file.'))
    from .materials import safe_filename
    data = {'course': course_id, 'user': request.user.pk, 'key': uuid.uuid4().hex,
                'size': form.validated_data['size'], 'filename': safe_filename(form.validated_data['filename'])}
    with partial_path(data).open('xb') as output:
        os.fchmod(output.fileno(), 0o600)
    return Response({'upload': signing.dumps(data, salt=UPLOAD_SALT), 'offset': 0,
                     'part_size': settings.MATERIAL_UPLOAD_PART_BYTES}, status=201)


class UploadPart(serializers.Serializer):
    upload = serializers.CharField()
    offset = serializers.IntegerField(min_value=0)


@api_view(['POST'])
def upload_part(request, course_id):
    manager_course(request, course_id)
    require_video()
    form = UploadPart(data=request.data)
    form.is_valid(raise_exception=True)
    data = upload_data(form.validated_data['upload'], course_id, request.user.pk)
    with locked_partial(data) as output:
        offset = os.fstat(output.fileno()).st_size
        if form.validated_data['offset'] != offset:
            raise UploadOffset(offset)
        parts = request.FILES.getlist('part')
        if len(parts) != 1 or not 0 < parts[0].size <= settings.MATERIAL_UPLOAD_PART_BYTES:
            raise ValidationError(translate('The file part is empty or too large.'))
        part = parts[0]
        if offset + part.size > data['size']:
            raise ValidationError(translate('The file part exceeds the declared file size.'))
        output.seek(offset)
        try:
            for chunk in part.chunks():
                output.write(chunk)
            output.flush()
        except Exception:
            output.truncate(offset)
            raise
        return Response({'offset': os.fstat(output.fileno()).st_size})


def finish_upload(token, row, user):
    require_video()
    data = upload_data(token, row.course_id, user.pk)
    with locked_partial(data) as output:
        size = os.fstat(output.fileno()).st_size
        if size != data['size']:
            raise UploadOffset(size)
        if output.read(8)[4:8] != b'ftyp':
            partial_path(data).unlink()
            raise ValidationError(translate('The file contents do not match the file type.'))
        row.file_key = data['key'] + '.mp4'
        row.filename, row.size = data['filename'], size
        destination = Path(settings.MEDIA_ROOT) / 'materials' / row.file_key
        os.fchmod(output.fileno(), 0o644)
        os.replace(partial_path(data), destination)
        return destination

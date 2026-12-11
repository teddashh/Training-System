"""Bounded local range delivery, or private nginx delivery after authorization."""
import re

from django.conf import settings
from django.http import Http404, HttpResponse, StreamingHttpResponse


def range_blocks(path, start, length):
    with path.open('rb') as source:
        source.seek(start)
        while length:
            block = source.read(min(length, 64 * 1024))
            if not block:
                break
            length -= len(block)
            yield block


def video_response(request, row, path, *, stream):
    from .materials import disposition
    # Never let a stored path become an arbitrary internal redirect.
    if not re.fullmatch(r'[0-9a-f]{32}\.mp4', row.file_key):
        raise Http404
    size = path.stat().st_size
    if settings.MATERIAL_ACCEL_PREFIX:
        # nginx sends the bytes with its own length and range headers. It also keeps an Accept-Ranges sent from
        # here, so the client would get that header twice.
        response = HttpResponse(content_type='video/mp4')
        response['X-Accel-Redirect'] = settings.MATERIAL_ACCEL_PREFIX + row.file_key
    else:
        start, end = 0, size - 1
        requested = request.headers.get('Range', '')
        match = re.fullmatch(r'bytes=(\d*)-(\d*)', requested) if ',' not in requested else None
        if match and any(match.groups()):
            first, last = match.groups()
            if first:
                start = int(first)
                end = min(int(last), size - 1) if last else size - 1
            else:
                start = max(0, size - int(last))
            if start >= size or start > end:
                response = HttpResponse(status=416, content_type='video/mp4')
                response['Content-Range'] = f'bytes */{size}'
                response['Content-Length'] = '0'
            else:
                response = StreamingHttpResponse(range_blocks(path, start, end - start + 1),
                                                 status=206, content_type='video/mp4')
                response['Content-Range'] = f'bytes {start}-{end}/{size}'
                response['Content-Length'] = str(end - start + 1)
        else:
            response = StreamingHttpResponse(range_blocks(path, 0, size), content_type='video/mp4')
            response['Content-Length'] = str(size)
        response['Accept-Ranges'] = 'bytes'
    response['Content-Disposition'] = 'inline' if stream else disposition(row.filename)
    response['Cache-Control'] = 'private, no-store'
    response['X-Content-Type-Options'] = 'nosniff'
    return response

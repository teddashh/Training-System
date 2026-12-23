"""Bounded lists for large directories and opt-in pages for legacy array endpoints."""

from rest_framework.exceptions import ValidationError
from rest_framework.pagination import BasePagination
from rest_framework.response import Response

from .i18n import translate


def directory_page(qs, params, default_size=50):
    try:
        page = max(1, int(params.get('page', 1)))
        page_size = min(100, max(1, int(params.get('page_size', default_size))))
    except (ValueError, TypeError):
        raise ValidationError(translate('Invalid page number.')) from None
    total = qs.count()
    # Filters or an edit can remove the final row of the current page.
    page = min(page, max(1, (total + page_size - 1) // page_size))
    offset = (page - 1) * page_size
    return qs[offset:offset + page_size], {'total': total, 'page': page, 'page_size': page_size}


class DirectoryPagination(BasePagination):
    def paginate_queryset(self, queryset, request, view=None):
        if 'page' not in request.query_params and 'page_size' not in request.query_params:
            return None
        rows, self.meta = directory_page(queryset, request.query_params, default_size=25)
        return rows

    def get_paginated_response(self, data):
        return Response({**self.meta, 'results': data})

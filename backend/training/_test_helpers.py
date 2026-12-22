"""Existing endpoint tests act as a player: retain only the start response's run.

Service-created fixtures register that same start payload. Plain APIClient remains
available for tests of missing/old runs; no GET or database lookup supplies a run.
"""
import re

from django.core.signals import request_finished
from django.db import close_old_connections
from rest_framework.test import APIClient as BaseAPIClient

from . import runtime_settings
from .models import SystemSettings
from .services import public_start_attempt
from .services import start_attempt as service_start_attempt

_fixture_runs = {}


def set_options(**values):
    """Store site options the way Settings does, for tests of a behaviour behind an option."""
    row, _ = SystemSettings.objects.get_or_create(pk=1)
    row.options = {**row.options, **values}
    row.save()
    runtime_settings.invalidate()


def close_quietly(response):
    """Close a streamed response without request_finished dropping the test's PostgreSQL connection."""
    request_finished.disconnect(close_old_connections)
    try:
        response.close()
    finally:
        request_finished.connect(close_old_connections)


def start_attempt(*args, **kwargs):
    attempt = service_start_attempt(*args, **kwargs)
    data = public_start_attempt(attempt)
    _fixture_runs[data['id']] = data['run']
    return attempt


class APIClient(BaseAPIClient):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.runs = {}

    def request(self, **kwargs):
        path = kwargs.get('PATH_INFO', '')
        match = re.fullmatch(r'/api/attempts/([^/]+)/(?:heartbeat/)?', path)
        if match and 'HTTP_X_ATTEMPT_RUN' not in kwargs:
            run = self.runs.get(match[1], _fixture_runs.get(match[1]))
            if run:
                kwargs['HTTP_X_ATTEMPT_RUN'] = run
        response = super().request(**kwargs)
        if (kwargs.get('REQUEST_METHOD') == 'POST'
                and (path == '/api/guest/exam/' or re.fullmatch(r'/api/exams/[^/]+/start/', path))
                and response.status_code == 200 and 'run' in response.data):
            self.runs[response.data['id']] = response.data['run']
        return response

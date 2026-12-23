"""Trusted Judge0 CE client. Only the configured remote service may evaluate code."""

import base64
import json
import re
import socket
import time
from contextlib import suppress
from http.client import HTTPConnection, HTTPException, HTTPSConnection
from threading import Timer
from urllib.parse import urlsplit

from django.conf import settings
from django.views.decorators.debug import sensitive_variables
from rest_framework.exceptions import ValidationError

from .i18n import translate

LANGUAGES = {'python': 'Python', 'c': 'C', 'cpp': 'C++', 'java': 'Java', 'bash': 'Bash', 'r': 'R', 'scilab': 'Scilab'}
INVALID_SPEC = 'Check the language, starter code, test cases and execution limits.'
INVALID_SOURCE = 'Enter a nonempty response of at most 20,000 characters and 64 KiB.'
LIMIT = 65536
MARKER = '{{submission}}'
TOTAL_SECONDS = 180
CASE_SECONDS = 20
HTTP_SECONDS = 5
MAX_REPLY = 8192
VERDICTS = {3: 'passed', 4: 'wrong_answer', 5: 'time_limit', 6: 'compile_error', 8: 'output_limit'}


class JudgeUnavailable(Exception):
    """A deployment, transport or protocol problem. Never grade it as a wrong answer."""


def _text(value, max_chars=4096):
    if isinstance(value, str) and len(value) <= max_chars and '\x00' not in value:
        try:
            return len(value.encode('utf-8')) <= LIMIT
        except UnicodeEncodeError:
            return False
    return False


def validate_source(source):
    if not _text(source, 20000) or not source.strip():
        raise ValidationError(translate(INVALID_SOURCE))
    return source


def _integer(value, low, high):
    if type(value) is not int or not low <= value <= high:
        raise ValidationError(translate(INVALID_SPEC))
    return value


def _case(case):
    if not isinstance(case, dict) or case.keys() - {'kind', 'stdin', 'expected', 'weight', 'harness'}:
        raise ValidationError(translate(INVALID_SPEC))
    kind = case.get('kind', 'stdin')
    stdin = case.get('stdin', '')
    if kind not in ('stdin', 'assertion', 'custom') or not _text(stdin):
        raise ValidationError(translate(INVALID_SPEC))
    result = {'kind': kind, 'stdin': stdin, 'weight': _integer(case.get('weight', 1), 1, 100)}
    if kind != 'assertion' or 'expected' in case:
        if not _text(case.get('expected')):
            raise ValidationError(translate(INVALID_SPEC))
        result['expected'] = case['expected']
    if kind == 'stdin':
        if 'harness' in case:
            raise ValidationError(translate(INVALID_SPEC))
    else:
        harness = case.get('harness')
        markers = 1 if kind == 'custom' else 0
        if not _text(harness) or not harness.strip() or harness.count(MARKER) != markers:
            raise ValidationError(translate(INVALID_SPEC))
        result['harness'] = harness
    return result


def validate_spec(spec):
    """Validate saved definitions independently of a particular worker's language inventory."""
    if not isinstance(spec, dict) or spec.keys() - {'language', 'starter_code', 'time_ms', 'memory_kib', 'tests'}:
        raise ValidationError(translate(INVALID_SPEC))
    language = spec.get('language')
    starter = spec.get('starter_code', '')
    tests = spec.get('tests')
    if (not isinstance(language, str) or language not in LANGUAGES or not _text(starter, 20000)
            or not isinstance(tests, list) or not 1 <= len(tests) <= 20):
        raise ValidationError(translate(INVALID_SPEC))
    return {
        'language': language, 'starter_code': starter,
        'time_ms': _integer(spec.get('time_ms', 2000), 100, 5000),
        'memory_kib': _integer(spec.get('memory_kib', 131072), 16384, 262144),
        'tests': [_case(item) for item in tests],
    }


def public_spec(spec):
    values = validate_spec(spec)
    return {'language': values['language'], 'starter_code': values['starter_code']}


@sensitive_variables()
def _target():
    """Settings only. A submission cannot select a server, credentials or compiler ID."""
    raw = getattr(settings, 'JUDGE_URL', '')
    ids = getattr(settings, 'JUDGE_LANGUAGE_IDS', {})
    token = getattr(settings, 'JUDGE_TOKEN', '')
    if (not isinstance(ids, dict) or not ids or ids.keys() - LANGUAGES.keys()
            or any(type(n) is not int or not 1 <= n <= 2**31 - 1 for n in ids.values())
            or len(set(ids.values())) != len(ids)
            or not isinstance(token, str) or not re.fullmatch(r'[!-~]{1,512}', token)
            or not isinstance(raw, str) or not raw.isascii() or re.search(r'[\s\x00-\x1f\x7f?#\\]', raw)):
        raise JudgeUnavailable
    try:
        url = urlsplit(raw)
        if not url.hostname or url.username is not None or url.port == 0:
            raise JudgeUnavailable
    except ValueError:
        raise JudgeUnavailable from None
    if url.scheme != 'https' and not (url.scheme == 'http' and url.hostname == '127.0.0.1'
                                     and getattr(settings, 'JUDGE_ALLOW_LOOPBACK', False) is True):
        raise JudgeUnavailable
    if not re.fullmatch(r'(?:/[a-zA-Z0-9_-]+)*/?', url.path):
        raise JudgeUnavailable
    return url, token, ids


def available_languages():
    try:
        _, _, ids = _target()
    except JudgeUnavailable:
        return []
    return [name for name in LANGUAGES if name in ids]


def _remaining(deadline):
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise JudgeUnavailable
    return remaining


def _unique_object(pairs):
    data = dict(pairs)
    if len(data) != len(pairs):
        raise JudgeUnavailable
    return data


def _interrupt(sock):
    with suppress(OSError):
        sock.shutdown(socket.SHUT_RDWR)


@sensitive_variables()
def _exchange(target, route, deadline, payload=None):
    """One direct request. No proxies, redirects, retries, cookies or response decompression."""
    url, token, _ = target
    connection = HTTPSConnection if url.scheme == 'https' else HTTPConnection
    stop = min(deadline, time.monotonic() + HTTP_SECONDS)
    client = connection(url.hostname, url.port, timeout=_remaining(stop))
    try:
        body = json.dumps(payload).encode() if payload is not None else None
        path = url.path.rstrip('/') + '/submissions/' + route
        client.connect()
        # Socket inactivity timeouts alone don't bound slow continuous responses.
        timer = Timer(_remaining(stop), _interrupt, args=(client.sock,))
        timer.start()
        try:
            client.request('POST' if body else 'GET', path, body=body, headers={
                'X-Auth-Token': token, 'Content-Type': 'application/json', 'Accept': 'application/json',
            })
            with client.getresponse() as reply:
                if (reply.status not in ((200, 201) if body else (200,))
                        or reply.headers.get_content_type() != 'application/json'
                        or reply.getheader('Content-Encoding') not in (None, 'identity')):
                    raise JudgeUnavailable
                expected = reply.length
                raw = reply.read(MAX_REPLY + 1)
                if expected is not None and expected != len(raw):
                    raise JudgeUnavailable
        finally:
            timer.cancel()
            timer.join()
        _remaining(stop)
        if len(raw) > MAX_REPLY:
            raise JudgeUnavailable
        data = json.loads(raw.decode('utf-8'), object_pairs_hook=_unique_object)
        if not isinstance(data, dict):
            raise JudgeUnavailable
        return data
    except (HTTPException, OSError, ValueError, RecursionError, OverflowError):
        raise JudgeUnavailable from None
    finally:
        client.close()


def _encoded(value):
    return base64.b64encode(value.encode('utf-8')).decode('ascii')


@sensitive_variables()
def _payload(language_id, spec, case, source):
    if case['kind'] == 'custom':
        # Literal substitution only. Never interpolate server state or other cases.
        source = case['harness'].replace(MARKER, source)
    elif case['kind'] == 'assertion':
        source += '\n' + case['harness']
    seconds = spec['time_ms'] / 1000
    data = {
        'language_id': language_id, 'source_code': _encoded(source), 'stdin': _encoded(case['stdin']),
        'cpu_time_limit': seconds, 'cpu_extra_time': 0, 'wall_time_limit': seconds + 2,
        'memory_limit': spec['memory_kib'], 'max_file_size': 64,
        'max_processes_and_or_threads': 32, 'number_of_runs': 1,
        'enable_per_process_and_thread_time_limit': False,
        'enable_per_process_and_thread_memory_limit': False,
        'enable_network': False, 'redirect_stderr_to_stdout': False,
    }
    if 'expected' in case:
        data['expected_output'] = _encoded(case['expected'])
    return data


@sensitive_variables()
def _verdict(target, payload, deadline):
    submitted = _exchange(target, '?base64_encoded=true&wait=false', deadline, payload)
    ticket = submitted.get('token')
    if not isinstance(ticket, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', ticket):
        raise JudgeUnavailable
    # The runner compares output. Never fetch logs, stdout, code or compiler messages.
    delay = 0.1
    while True:
        summary = _exchange(target, ticket + '?fields=status_id,memory', deadline)
        status = summary.get('status_id')
        memory = summary.get('memory')
        if type(status) is not int or (memory is not None and (type(memory) is not int or memory < 0)):
            raise JudgeUnavailable
        if status in (1, 2):
            time.sleep(min(_remaining(deadline), delay))
            delay = min(delay * 2, 1)
            continue
        if status in (7, 9, 10, 11, 12):
            return 'memory_limit' if memory and memory >= payload['memory_limit'] else 'runtime_error'
        if status not in VERDICTS or (status == 3 and memory and memory > payload['memory_limit']):
            raise JudgeUnavailable
        return VERDICTS[status]


@sensitive_variables()
def evaluate(spec, source):
    """Grade only completed remote work. An incomplete job never yields a partial mark."""
    spec = validate_spec(spec)
    source = validate_source(source)
    target = _target()
    language_id = target[2].get(spec['language'])
    if not language_id:
        raise JudgeUnavailable
    deadline = time.monotonic() + TOTAL_SECONDS
    earned = possible = 0
    cases = []
    for case in spec['tests']:
        payload = _payload(language_id, spec, case, source)
        status = _verdict(target, payload, min(deadline, time.monotonic() + CASE_SECONDS))
        possible += case['weight']
        if status == 'passed':
            earned += case['weight']
        cases.append({'status': status, 'weight': case['weight']})
    return {'passed': earned == possible, 'earned': earned, 'possible': possible, 'cases': cases}

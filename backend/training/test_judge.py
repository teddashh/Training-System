"""Protocol-only tests. No submission is interpreted, compiled or executed."""

import base64
import json
import secrets

from django.test import TestCase, override_settings
from rest_framework.exceptions import ValidationError

from . import judge

LANGUAGES = ('python', 'c', 'cpp', 'java', 'bash', 'r', 'scilab')


def spec(**fields):
    return {'language': 'python', 'tests': [{'stdin': 'input', 'expected': 'output'}], **fields}


class JudgeContractTests(TestCase):
    def test_judge_environment_language_map_is_strict(self):
        from config.settings import judge_languages
        from django.core.exceptions import ImproperlyConfigured

        self.assertEqual(judge_languages('{}'), {})
        self.assertEqual(judge_languages('{"python": 71}'), {'python': 71})
        for raw in ('[]', 'null', '{', '{"python": true}', '{"python": 71, "python": 75}', '{"r": -1}'):
            with self.subTest(raw=raw), self.assertRaises(ImproperlyConfigured):
                judge_languages(raw)

    def test_seven_languages_and_projection_never_includes_private_cases(self):
        self.assertEqual(tuple(judge.LANGUAGES), LANGUAGES)
        for language in LANGUAGES:
            data = spec(language=language, starter_code='prompt\n')
            normalized = judge.validate_spec(data)
            self.assertEqual(judge.validate_spec(normalized), normalized)
            self.assertEqual(judge.public_spec(normalized), {'language': language, 'starter_code': 'prompt\n'})
            self.assertEqual(normalized['tests'][0], {'kind': 'stdin', 'stdin': 'input', 'expected': 'output', 'weight': 1})
            self.assertEqual(normalized['time_ms'], 2000)
            self.assertEqual(normalized['memory_kib'], 131072)

    def test_reject_invalid_resources_and_runtime_options(self):
        for fields in ({'language': 'unknown'}, {'language': []}, {'tests': []}, {'tests': None},
                       {'tests': [{'expected': ''}] * 21}, {'time_ms': 99}, {'time_ms': 5001},
                       {'memory_kib': 16383}, {'memory_kib': 262145}, {'time_ms': True}, {'memory_kib': 1e5},
                       {'callback_url': 'disabled'}, {'enable_network': True}, {'starter_code': 'x' * 20001}):
            with self.subTest(fields=fields.keys()), self.assertRaises(ValidationError):
                judge.validate_spec(spec(**fields))
        for data in (None, [], 1, True):
            with self.assertRaises(ValidationError):
                judge.validate_spec(data)
        for source in (None, 1, [], '', '    ', 'x\x00', '\ud800', 'x' * 20001, '🟣' * 17000):
            with self.assertRaises(ValidationError):
                judge.validate_source(source)
        self.assertEqual(judge.validate_source('  work\n'), '  work\n')

    def test_authoring_inputs_are_bounded_and_cannot_set_runner_controls(self):
        for case in (None, 1, 'bad', {}, {'kind': []}, {'kind': 'stdin'}, {'kind': 'external'},
                     {'kind': 'custom', 'harness': 'missing', 'expected': 'x'},
                     {'kind': 'custom', 'harness': '{{submission}}' * 2, 'expected': 'x'},
                     {'kind': 'assertion', 'harness': ''}, {'kind': 'assertion', 'harness': '{{submission}}'},
                     {'expected': 'x', 'harness': 'bad'}, {'expected': 42}, {'expected': 'x', 'hidden': False},
                     {'expected': 'x', 'weight': 0}, {'expected': 'x', 'weight': True}, {'expected': 'x', 'weight': 101},
                     {'expected': 'x' * 4097}, {'expected': 'x', 'stdin': 'x' * 4097},
                     {'expected': 'x', 'additional_files': ''}, {'expected': 'x', 'compiler_options': ''}):
            with self.assertRaises(ValidationError):
                judge.validate_spec(spec(tests=[case]))

    @override_settings(JUDGE_URL='', JUDGE_TOKEN='', JUDGE_LANGUAGE_IDS={})
    def test_disable_unconfigured_targets_and_never_guess_language_ids(self):
        self.assertEqual(judge.available_languages(), [])
        token = secrets.token_urlsafe()
        with self.settings(JUDGE_TOKEN=token, JUDGE_URL='https://judge.invalid/v1'):
            self.assertEqual(judge.available_languages(), [])
            with self.settings(JUDGE_LANGUAGE_IDS={'scilab': 551, 'c': 1}):
                self.assertEqual(judge.available_languages(), ['c', 'scilab'])
            for mapping in ({'unknown': 12}, {'r': -1}, {'r': '23'}, {'r': True}, {'c': 3, 'java': 3}, None):
                with self.settings(JUDGE_LANGUAGE_IDS=mapping):
                    self.assertEqual(judge.available_languages(), [])
        with self.settings(JUDGE_TOKEN=token, JUDGE_LANGUAGE_IDS={'r': 5}):
            for endpoint in ('http://127.0.0.1', 'http://judge.invalid', 'https://judge.invalid/?unsafe',
                             'https://judge.invalid/#fragment', 'https://user@judge.invalid',
                             'https://judge.invalid/../', 'https://judge.invalid:0', 'https://judge.invalid/\r\n'):
                with self.settings(JUDGE_URL=endpoint):
                    self.assertEqual(judge.available_languages(), [])


@override_settings(JUDGE_ALLOW_LOOPBACK=True)
class JudgeClientTests(TestCase):
    """A loopback server that records envelopes and replays inert fixtures."""

    def setUp(self):
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        from threading import Thread

        self.calls = []
        self.responses = []
        token = secrets.token_urlsafe()
        calls, replies = self.calls, self.responses

        class Stub(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                size = int(self.headers.get('Content-Length', '0'))
                values = json.loads(self.rfile.read(size)) if size else None
                calls.append((self.path, values, self.headers.get('X-Auth-Token') == token))
                status, result = replies.pop(0) if replies else (500, {})
                if callable(result):
                    result = result()
                raw = result if isinstance(result, bytes) else json.dumps(result).encode()
                self.send_response(status)
                self.send_header('Content-Type', 'application/json')
                if status == 307:
                    self.send_header('Location', '/must-not-follow')
                self.send_header('Content-Length', str(len(raw)))
                self.end_headers()
                try:
                    self.wfile.write(raw)
                except BrokenPipeError:
                    pass  # A timeout test closes the connection before the stub replies.

            do_POST = do_GET

        server = ThreadingHTTPServer(('127.0.0.1', 0), Stub)
        thread = Thread(target=server.serve_forever, kwargs={'poll_interval': 0.01}, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(thread.join, 2)
        self.addCleanup(server.shutdown)
        config = self.settings(JUDGE_TOKEN=token, JUDGE_URL=f'http://127.0.0.1:{server.server_port}/judge/',
                               JUDGE_LANGUAGE_IDS={name: i + 401 for i, name in enumerate(LANGUAGES)})
        config.enable()
        self.addCleanup(config.disable)

    def test_each_case_uses_a_bounded_envelope_and_only_status_and_weights_survive(self):
        hidden = secrets.token_urlsafe()
        tests = [
            {'kind': 'stdin', 'stdin': hidden, 'expected': 'answer\n', 'weight': 7},
            {'kind': 'assertion', 'harness': 'teacher fragment', 'weight': 2},
            {'kind': 'custom', 'harness': 'first\n{{submission}}\nlast', 'expected': 'yes'},
        ]
        for i, status in enumerate([3, 4, 6]):
            self.responses.extend([(201, {'token': f'case-{i}'}), (200, {'status_id': status, 'stdout': hidden,
                                   'message': hidden, 'stderr': hidden, 'compile_output': hidden})])
        result = judge.evaluate(spec(tests=tests, language='scilab', time_ms=800, memory_kib=32768), 'work')
        self.assertNotIn(hidden, str(result))
        self.assertEqual(result, {
            'passed': False, 'earned': 7, 'possible': 10,
            'cases': [{'status': 'passed', 'weight': 7}, {'status': 'wrong_answer', 'weight': 2},
                      {'status': 'compile_error', 'weight': 1}],
        })
        self.assertEqual(len(self.calls), 6)
        for i, (target, body, authenticated) in enumerate(self.calls):
            self.assertTrue(authenticated)
            if body is not None:
                self.assertEqual(target, '/judge/submissions/?base64_encoded=true&wait=false')
                self.assertEqual(body['language_id'], 407)
                self.assertFalse(body['enable_network'])
                self.assertEqual(body['cpu_time_limit'], 0.8)
                self.assertEqual(body['memory_limit'], 32768)
                self.assertLessEqual(body['max_file_size'], 64)
                self.assertLessEqual(body['wall_time_limit'], 7)
                self.assertLessEqual(body['max_processes_and_or_threads'], 32)
                self.assertNotIn('callback_url', body)
                self.assertNotIn('additional_files', body)
            else:
                self.assertEqual(target, f'/judge/submissions/case-{i // 2}?fields=status_id,memory')
        posts = [item[1] for item in self.calls[::2]]
        self.assertTrue(base64.b64decode(posts[0]['stdin']).decode() == hidden)
        self.assertEqual(base64.b64decode(posts[0]['expected_output']), b'answer\n')
        self.assertEqual(base64.b64decode(posts[1]['source_code']), b'work\nteacher fragment')
        self.assertEqual(base64.b64decode(posts[2]['source_code']), b'first\nwork\nlast')
        self.assertNotIn('expected_output', posts[1])

    def test_async_poll_and_verdicts(self):
        self.responses.extend([(201, {'token': 'queued'}), (200, {'status_id': 1}), (200, {'status_id': 2}),
                               (200, {'status_id': 3, 'memory': 100})])
        result = judge.evaluate(spec(), 'candidate')
        self.assertTrue(result['passed'])
        self.assertEqual(result['possible'], 1)
        for number, memory, status in [(5, 0, 'time_limit'), (7, 131072, 'memory_limit'),
                                      (8, None, 'output_limit'), (11, 5, 'runtime_error')]:
            self.responses.extend([(201, {'token': 'case'}), (200, {'status_id': number, 'memory': memory})])
            result = judge.evaluate(spec(), 'candidate')
            self.assertEqual(result['cases'][0]['status'], status)
            self.assertEqual(result['earned'], 0)

    def test_reject_bad_responses_without_leaking_operator_or_submission_data(self):
        hidden = secrets.token_urlsafe()
        for status, data in [(307, {}), (201, {'token': '../private'}), (201, {'token': 4}),
                             (401, {'detail': hidden}), (500, hidden.encode()), (201, b'['),
                             (201, []), (201, b'x' * 8193)]:
            self.responses.append((status, data))
            before = len(self.calls)
            with self.assertRaises(judge.JudgeUnavailable) as error:
                judge.evaluate(spec(), hidden)
            self.assertNotIn(hidden, str(error.exception))
            self.assertEqual(len(self.calls), before + 1)
        for bad in ({'status_id': 13}, {'status_id': 14}, {'status_id': 99}, {'status_id': True},
                    {'status_id': 3, 'memory': 'invalid'}, {}, {'status_id': 3.0}):
            self.responses.extend([(201, {'token': 'case'}), (200, bad)])
            with self.assertRaises(judge.JudgeUnavailable):
                judge.evaluate(spec(), 'candidate')

    def test_no_dispatch_when_invalid_unconfigured_or_over_deadline(self):
        from unittest.mock import patch

        with self.settings(JUDGE_LANGUAGE_IDS={'bash': 3}), self.assertRaises(judge.JudgeUnavailable):
            judge.evaluate(spec(), 'candidate')
        with self.settings(JUDGE_ALLOW_LOOPBACK=False), self.assertRaises(judge.JudgeUnavailable):
            judge.evaluate(spec(), 'candidate')
        with self.assertRaises(ValidationError):
            judge.evaluate(spec(), '')
        with patch.object(judge, 'TOTAL_SECONDS', 0), self.assertRaises(judge.JudgeUnavailable):
            judge.evaluate(spec(), 'candidate')
        self.assertEqual(self.calls, [])

    def test_all_seven_compiler_ids_are_exactly_the_explicit_mapping(self):
        for index, language in enumerate(LANGUAGES):
            self.responses.extend([(201, {'token': 'case'}), (200, {'status_id': 3})])
            result = judge.evaluate(spec(language=language), 'payload')
            self.assertEqual(result['earned'], 1)
            self.assertEqual(self.calls[-2][1]['language_id'], 401 + index)

    def test_timeout_interrupts_live_request_and_next_case_is_not_sent(self):
        import threading
        from unittest.mock import patch

        entered = threading.Event()
        release = threading.Event()

        def stalled_response():
            entered.set()
            release.wait(timeout=2)
            return {'token': 'late'}

        self.responses.append((201, stalled_response))
        try:
            with patch.object(judge, 'HTTP_SECONDS', 0.25), self.assertRaises(judge.JudgeUnavailable):
                judge.evaluate(spec(tests=[{'expected': 'answer'}] * 2), 'work')
            self.assertTrue(entered.is_set())
            self.assertEqual(len(self.calls), 1)
            self.assertFalse(any(getattr(thread, 'function', None) is judge._interrupt
                                 for thread in threading.enumerate()))
        finally:
            release.set()

    def test_service_failure_after_a_passing_case_discards_partial_result(self):
        self.responses.extend([(201, {'token': 'case'}), (200, {'status_id': 3}), (503, {})])
        with self.assertRaises(judge.JudgeUnavailable):
            judge.evaluate(spec(tests=[{'expected': 'answer'}] * 2), 'work')

    def test_runner_status_is_not_accepted_from_an_ambiguous_envelope(self):
        for raw in (b'{"status_id":4,"status_id":3}', b'{"status_id":3,"memory":NaN}'):
            self.responses.extend([(201, {'token': 'case'}), (200, raw)])
            with self.assertRaises(judge.JudgeUnavailable):
                judge.evaluate(spec(), 'work')

"""Exercise the historical API through an actual local HTTP socket with a cookie jar."""
import json
import secrets
from http.cookiejar import CookieJar
from urllib.error import HTTPError
from urllib.request import HTTPCookieProcessor, ProxyHandler, Request, build_opener

from django.conf import settings
from django.test import LiveServerTestCase, override_settings

from .models import AttemptBudget, Course, Enrollment, User


@override_settings(PASSWORD_SIGN_IN=True, CSRF_COOKIE_SECURE=False, SESSION_COOKIE_SECURE=False,
                   SESSION_COOKIE_NAME='test_session', CSRF_COOKIE_NAME='test_csrf')
class LegacyHttp(LiveServerTestCase):
    host = '127.0.0.1'

    def setUp(self):
        self.jar = CookieJar()
        self.http = build_opener(ProxyHandler({}), HTTPCookieProcessor(self.jar))
        self.password = secrets.token_urlsafe()
        self.teacher = User.objects.create_user('synthetic-author', password=self.password, role='instructor')
        self.learner = User.objects.create_user('synthetic-learner', password=self.password, role='learner')
        self.course = Course.objects.create(owner=self.teacher, title='Local practice', published=True)
        Enrollment.objects.create(user=self.learner, course=self.course)

    def call(self, endpoint, data=None, *, method=None, expected=200, csrf=True):
        headers = {'Content-Type': 'application/json', 'Origin': self.live_server_url}
        if csrf:
            for cookie in self.jar:
                if cookie.name == settings.CSRF_COOKIE_NAME:
                    headers['X-CSRFToken'] = cookie.value
        request = Request(self.live_server_url+'/api/'+endpoint, headers=headers, method=method,
                          data=None if data is None else json.dumps(data).encode('utf-8'))
        try:
            response = self.http.open(request, timeout=10)
        except HTTPError as error:
            response = error
        with response:
            self.assertEqual(response.status, expected, endpoint)
            return json.load(response) if response.status != 204 else None

    def test_session_policy_and_end_to_end_exam_over_http(self):
        teacher = {'username': self.teacher.username, 'password': self.password}
        self.call('auth/session/')
        self.call('login/', teacher, csrf=False, expected=403)
        with self.settings(PASSWORD_SIGN_IN=False):
            self.call('login/', teacher, expected=403)
        signed_in = self.call('login/', teacher, expected=201)
        self.assertNotIn('token', signed_in)
        question = self.call('questions/', {'type': 'string', 'description': 'Enter the printed code',
                                             'solution': ['green']}, expected=201)
        self.assertEqual(self.call(f'questions/{question["id"]}/')['type'], 'string')
        quiz = {'description': 'Check in', 'course': self.course.pk, 'attempts_allowed': 1}
        key = self.call('quizzes/', quiz, expected=201)['id']
        paper = self.call('questionpapers/', {'quiz': key, 'fixed_questions': [question['id']]}, expected=201)
        self.assertEqual(self.call(f'questionpapers/{key}/')['fixed_questions'], [question['id']])
        self.call(f'quizzes/{key}/', {**quiz, 'active': True}, method='PUT')
        self.jar.clear()
        self.call('auth/session/')
        self.call('login/', {**teacher, 'username': self.learner.username}, expected=201)
        self.call('questions/', expected=403)
        self.assertEqual(self.call('get_courses.json')[0]['name'], self.course.title)
        detail = self.call(f'course/{self.course.pk}/')
        self.assertEqual(detail['learning_module'][0]['learning_unit'][0]['quiz']['id'], key)
        launch = f'start_quiz/{self.course.pk}/{key}/'
        self.call(launch, csrf=False, expected=403)
        sitting = self.call(launch, expected=201)['answerpaper']
        self.assertNotIn('green', str(sitting))
        self.assertEqual(self.call('answerpapers/', {'course': self.course.pk, 'question_paper': paper['id'],
                                                    'attempt_number': 1})['id'], sitting['id'])
        saved = self.call(f'validate/{sitting["id"]}/{sitting["questions"][0]["id"]}/', {'answer': 'green'})
        self.assertEqual(self.call(f'validate/{saved["uid"]}/')['status'], 'saved')
        self.call(f'quit/{sitting["id"]}/', csrf=False, expected=403)
        result = self.call(f'quit/{sitting["id"]}/')
        self.assertEqual(result['percent'], 100)
        self.assertEqual(self.call(f'validate/{saved["uid"]}/')['status'], 'withheld')
        self.assertEqual(AttemptBudget.objects.get().used, 1)

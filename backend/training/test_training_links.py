"""Training links share the existing mailbox proof and guest quiz machinery."""
import re
from datetime import timedelta
from unittest.mock import patch

from django.core import mail
from django.db import IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.test import TestCase, TransactionTestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied

from ._test_helpers import APIClient, close_quietly
from .models import (Attempt, AuditEvent, AuthRate, Course, CourseAssessment, CourseMaterial, Exam, GeneralInvitation,
                     GuestEmailChallenge, Identity, Invitation, ScormPackage, TrainingLink,
                     TrainingLinkVisitor, User)
from .services import hash_token
from .test_material_settings import MaterialFixtures
from .training_links import training_pending_info, training_token


@override_settings(DEBUG=True, EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
class TrainingLinkTests(MaterialFixtures, TestCase):
    def test_view_status_is_read_only_and_uses_training_link_scope_and_timing(self):
        row = self.material(access='view', timing='always')
        client, _ = self.enter(self.create_link(materials='outside'))
        self.assert_view_status(client, row, 204, guest=True)
        visitor = TrainingLinkVisitor.objects.get()
        attempt = self.attempt(identity=visitor.identity)
        self.assert_view_status(client, row, 403, guest=True)
        attempt.status = 'graded'; attempt.save(update_fields=['status'])
        self.assert_view_status(client, row, 204, guest=True)
        link = visitor.link
        link.materials = 'before'; link.save(update_fields=['materials'])
        self.assert_view_status(client, row, 403, guest=True)
        link.materials = 'always'; link.save(update_fields=['materials'])
        self.assert_view_status(client, row, 204, guest=True)
        other = Course.objects.create(owner=self.owner, title='Unrelated', published=True, delivery_mode='scheduled')
        self.assert_view_status(client, self.material(course=other), 404, guest=True)
        self.assert_view_status(client, self.material(file_key='slides.pptx'), 404, guest=True)
        self.assert_view_status(client, self.material(access='download'), 204, guest=True)
        link.revoked = True; link.save(update_fields=['revoked'])
        self.assert_view_status(client, row, 403, guest=True)

    def create_link(self, **changes):
        response = self.manager.post(self.base + 'links/', changes, format='json')
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(response['Cache-Control'], 'no-store')
        return response.json()

    def exchange(self, link, client=None):
        client = client or APIClient()
        response = client.post('/api/guest/training/exchange/', {'token': link['url'].split('#')[1]}, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.json(), {'email_required': True, 'kind': 'training', 'title': self.course.title})
        return client

    def request_code(self, client, email='visitor@example.test'):
        response = client.post('/api/guest/email/request/', {'email': email}, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(mail.outbox[-1].to, [email.strip().casefold()])
        return re.search(r'\b\d{6}\b', mail.outbox[-1].body).group()

    def enter(self, link=None, email='visitor@example.test'):
        client = self.exchange(link or self.create_link())
        code = self.request_code(client, email)
        response = client.post('/api/guest/email/verify/', {'code': code}, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        return client, response.json()

    def test_manager_list_create_limits_revoke_and_mail_off(self):
        first = self.create_link()
        self.assertEqual(set(first), {'id', 'materials', 'max_attempts', 'expires_at', 'revoked', 'created_at',
                                     'state', 'participants', 'url'})
        self.assertEqual((first['materials'], first['max_attempts'], first['participants'], first['state']), ('set', 1, 0, 'active'))
        link = TrainingLink.objects.get(pk=first['id'])
        self.assertEqual(hash_token(training_token(link)), link.token_hash)
        self.assertAlmostEqual((link.expires_at - self.now).total_seconds() / 86400, 90, places=2)
        second = self.create_link(materials='outside', days=365, max_attempts=100)
        rows = self.manager.get(self.base + 'links/')
        self.assertEqual(rows['Cache-Control'], 'no-store')
        self.assertEqual([row['id'] for row in rows.json()], [second['id'], first['id']])
        for options in ({'materials': 'none'}, {'materials': 'bad'}, {'days': 0}, {'days': 366},
                        {'max_attempts': 0}, {'max_attempts': 101}):
            self.assertEqual(self.manager.post(self.base + 'links/', options, format='json').status_code, 400)
        with patch('training.training_links.mail_enabled', return_value=False):
            response = self.manager.post(self.base + 'links/', {}, format='json')
            self.assertEqual(response.status_code, 400)
            self.assertEqual(response.json(), ['Email is off.'])
        for method, url in [('get', self.base + 'links/'), ('post', self.base + 'links/'),
                            ('post', self.base + f"links/{first['id']}/revoke/")]:
            response = getattr(self.reader, method)(url)
            self.assertEqual(response.status_code, 403)
        for _ in range(2):
            self.assertEqual(self.manager.post(self.base + f"links/{first['id']}/revoke/", {}).json(), {'ok': True})
        self.assertEqual(AuditEvent.objects.filter(action='training_link.created').count(), 2)
        self.assertEqual(AuditEvent.objects.filter(action='training_link.revoked').count(), 1)
        rows = self.manager.get(self.base + 'links/').json()
        self.assertEqual((rows[1]['state'], rows[1]['url']), ('revoked', None))
        TrainingLink.objects.filter(pk=second['id']).update(expires_at=self.now - timedelta(seconds=1))
        self.assertEqual(self.manager.get(self.base + 'links/').json()[0]['state'], 'expired')

    def test_list_is_limited_to_fifty(self):
        for _ in range(51):
            self.create_link()
        self.assertEqual(len(self.manager.get(self.base + 'links/').json()), 50)

    def test_exchange_generic_refusals_rechecks_and_cross_kind_clear(self):
        unknown = APIClient().post('/api/guest/exchange/', {'token': 'unknown'}, format='json')
        link = self.create_link()
        for changes in ({'revoked': True}, {'expires_at': self.now - timedelta(days=1)}, {}):
            row = TrainingLink.objects.get(pk=link['id'])
            row.revoked = False
            row.expires_at = self.now + timedelta(days=1)
            for key, value in changes.items():
                setattr(row, key, value)
            row.save()
            self.course.published = bool(changes); self.course.save()
            response = APIClient().post('/api/guest/training/exchange/', {'token': link['url'].split('#')[1]}, format='json')
            self.assertEqual((response.status_code, response.json()), (unknown.status_code, unknown.json()))
        self.course.published = True; self.course.save()
        row.revoked = False; row.expires_at = self.now + timedelta(days=1); row.save()
        with patch('training.training_links.mail_enabled', return_value=False):
            response = APIClient().post('/api/guest/training/exchange/', {'token': link['url'].split('#')[1]}, format='json')
            self.assertEqual((response.status_code, response.json()), (unknown.status_code, unknown.json()))
        response = APIClient().post('/api/guest/training/exchange/', {'token': 'unknown'}, format='json')
        self.assertEqual((response.status_code, response.json()), (unknown.status_code, unknown.json()))
        self.course.release_at = self.now + timedelta(days=1); self.course.save()
        response = APIClient().post('/api/guest/training/exchange/', {'token': link['url'].split('#')[1]}, format='json')
        self.assertEqual((response.status_code, response.json()), (unknown.status_code, unknown.json()))
        self.course.release_at = None; self.course.save()
        client = self.exchange(link)
        self.assertEqual(client.get('/api/guest/training/').json()['kind'], 'training')
        self.course.published = False; self.course.save()
        self.assertEqual(client.get('/api/guest/training/').status_code, 403)
        self.course.published = True; self.course.save()
        general = self.manager.post('/api/general-invitations/', {'exam': self.exam.pk}, format='json').json()
        client.post('/api/guest/exchange/', {'token': general['url'].split('#')[1]}, format='json')
        self.assertNotIn('guest_pending_training', client.session)
        self.exchange(link, client)
        self.assertNotIn('guest_pending_general', client.session)
        self.assertNotIn('guest_invitation', client.session)
        self.request_code(client)
        client.post('/api/guest/training/exchange/', {'token': 'unknown'}, format='json')
        self.assertNotIn('guest_challenge', client.session)
        self.assertNotIn('guest_pending_training', client.session)
        self.assertEqual(APIClient().get('/api/guest/training/').status_code, APIClient().get('/api/guest/exam/').status_code)

    def test_real_email_flow_visitor_identity_and_invitations_idempotent(self):
        from .runtime_settings import verification_brand
        link = self.create_link(max_attempts=3)
        self.learner.email = 'reader@example.test'; self.learner.save()
        client, payload = self.enter(link, email=' Reader@Example.Test ')
        self.assertEqual(mail.outbox[-1].subject, f'{verification_brand()} training verification')
        self.assertEqual(payload['recipient'], 'reader@example.test')
        self.assertEqual(payload['lessons']['state'], 'open')
        self.assertTrue(payload['lessons']['blocks'])
        visitor = TrainingLinkVisitor.objects.get()
        self.assertEqual(visitor.identity.user_id, self.learner.pk)
        self.assertNotIn('guest_pending_training', client.session)
        self.assertNotIn('guest_challenge', client.session)
        self.assertEqual(client.get('/api/guest/training/').status_code, 200)
        self.assertEqual(Invitation.objects.filter(training_link_id=link['id']).count(), 1)
        inv = Invitation.objects.get(training_link_id=link['id'])
        self.assertEqual((inv.max_attempts, inv.verification_email, inv.require_email_verification), (3, 'reader@example.test', True))
        self.assertEqual(inv.expires_at, visitor.link.expires_at)
        self.assertEqual(AuditEvent.objects.filter(action='training_link.visited').count(), 1)
        client, _ = self.enter(link, email='reader@example.test')
        self.assertEqual(TrainingLinkVisitor.objects.count(), 1)
        self.assertEqual(Invitation.objects.filter(training_link_id=link['id']).count(), 1)
        self.assertEqual(AuditEvent.objects.filter(action='training_link.visited').count(), 1)
        self.assertEqual(self.manager.get(self.base + 'links/').json()[0]['participants'], 1)
        self.assertEqual(client.post('/api/guest/end/', {}).status_code, 200)
        self.assertFalse(any(key.startswith('guest_') for key in client.session.keys()))

    def test_verified_training_access_survives_mail_off(self):
        row = self.material()
        link = self.create_link()
        client, _ = self.enter(link)
        with patch('training.training_links.mail_enabled', return_value=False), \
                patch('training.views.mail_enabled', return_value=False):
            self.assertEqual(client.get('/api/guest/training/').status_code, 200)
            self.assertEqual(client.post('/api/guest/training/quiz/', {'exam': self.exam.pk}, format='json').status_code, 200)
            self.assertEqual(client.get('/api/guest/exam/').status_code, 200)
            response = client.get(f'/api/guest/materials/{row.pk}/download/')
            self.assertEqual(response.status_code, 200)
            close_quietly(response)
            response = APIClient().post('/api/guest/training/exchange/',
                {'token': link['url'].split('#')[1]}, format='json')
            self.assertEqual(response.status_code, 403)
            self.assertEqual(response.json(), {'detail': 'This invitation link is invalid.'})

    def test_pending_training_requires_mail_through_locked_verification(self):
        link = self.create_link()
        client = self.exchange(link)
        code = self.request_code(client)
        with patch('training.training_links.mail_enabled', return_value=False):
            with self.assertRaises(PermissionDenied):
                training_pending_info(TrainingLink.objects.select_related('course').get(pk=link['id']))
            self.assertEqual(client.get('/api/guest/training/').status_code, 403)
        # Mail can turn off between the pending check and the verification lock.
        with patch('training.training_links.mail_enabled', side_effect=[True, False]):
            response = client.post('/api/guest/email/verify/', {'code': code}, format='json')
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json(), {'detail': 'This invitation link is invalid.'})
        self.assertFalse(TrainingLinkVisitor.objects.exists())
        self.assertTrue(GuestEmailChallenge.objects.exists())

    def test_existing_training_invitations_skip_link_lock_and_writes(self):
        client, _ = self.enter()
        self.assertEqual(client.get('/api/guest/training/').status_code, 200)
        invitations = Invitation.objects.count()
        audits = AuditEvent.objects.count()
        with patch('training.training_links.locked_training') as locked:
            self.assertEqual(client.get('/api/guest/training/').status_code, 200)
            self.assertEqual(client.post('/api/guest/training/quiz/', {'exam': self.exam.pk}, format='json').status_code, 200)
            locked.assert_not_called()
        self.assertEqual(Invitation.objects.count(), invitations)
        self.assertEqual(AuditEvent.objects.count(), audits)
        self.exam.published = False; self.exam.save()
        self.assertEqual(client.get('/api/guest/training/').json()['quizzes'], [])
        self.assertEqual(client.post('/api/guest/training/quiz/', {'exam': self.exam.pk}, format='json').status_code, 403)
        self.exam.published = True; self.exam.save()
        self.course.assessment_links.all().delete()
        self.assertEqual(client.get('/api/guest/training/').json()['quizzes'], [])
        self.assertEqual(client.post('/api/guest/training/quiz/', {'exam': self.exam.pk}, format='json').status_code, 403)

    def test_two_training_visitors_have_separate_quiz_invitations(self):
        link = self.create_link()
        first, _ = self.enter(link, email='first@example.test')
        second, _ = self.enter(link, email='second@example.test')
        for client in (first, second):
            self.assertEqual(client.post('/api/guest/training/quiz/', {'exam': self.exam.pk}, format='json').status_code, 200)
        invitations = Invitation.objects.filter(training_link_id=link['id'], exam=self.exam)
        self.assertEqual(invitations.count(), 2)
        self.assertEqual(invitations.values('identity_id').distinct().count(), 2)
        self.assertNotEqual(first.session['guest_invitation'], second.session['guest_invitation'])

    def test_training_quiz_invitation_requires_quiz_to_remain_linked(self):
        client, _ = self.enter()
        response = client.post('/api/guest/training/quiz/', {'exam': self.exam.pk}, format='json')
        self.assertEqual(response.status_code, 200)
        CourseAssessment.objects.filter(course=self.course, exam=self.exam).delete()
        for method in (client.get, client.post):
            response = method('/api/guest/exam/')
            self.assertEqual(response.status_code, 403)
            self.assertEqual(response.json(), {'detail': 'This invitation has expired or is no longer active.'})
        CourseAssessment.objects.create(course=self.course, exam=self.exam)
        self.assertEqual(client.get('/api/guest/exam/').status_code, 200)
        self.assertEqual(client.post('/api/guest/exam/', {}, format='json').status_code, 200)

    def test_training_payload_omits_revoked_and_expired_invitations(self):
        client, _ = self.enter()
        inv = Invitation.objects.get()
        for revoked, expires_at in ((True, inv.expires_at), (False, self.now - timedelta(seconds=1))):
            with self.subTest(revoked=revoked):
                inv.revoked, inv.expires_at = revoked, expires_at
                inv.save()
                response = client.get('/api/guest/training/')
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json()['quizzes'], [])
                self.assertEqual(client.post('/api/guest/training/quiz/',
                    {'exam': self.exam.pk}, format='json').status_code, 403)
        inv.expires_at = self.now + timedelta(days=1); inv.save()
        self.assertEqual(len(client.get('/api/guest/training/').json()['quizzes']), 1)

    def test_disabled_training_account_is_refused_at_verification(self):
        self.learner.email = 'disabled@example.test'; self.learner.save()
        client = self.exchange(self.create_link())
        code = self.request_code(client, self.learner.email)
        self.learner.is_active = False; self.learner.save()
        response = client.post('/api/guest/email/verify/', {'code': code}, format='json')
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json(), {'detail': 'This participant account is disabled.'})
        self.assertFalse(TrainingLinkVisitor.objects.exists())
        self.assertFalse(Invitation.objects.exists())
        self.assertNotIn('guest_training_visitor', client.session)

    def test_training_link_revoked_after_code_request_is_refused_at_verification(self):
        link = self.create_link()
        client = self.exchange(link)
        code = self.request_code(client)
        response = self.manager.post(self.base + f"links/{link['id']}/revoke/", {})
        self.assertEqual(response.status_code, 200)
        response = client.post('/api/guest/email/verify/', {'code': code}, format='json')
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json(), {'detail': 'This invitation link is invalid.'})
        self.assertFalse(TrainingLinkVisitor.objects.exists())
        self.assertFalse(Invitation.objects.exists())
        self.assertNotIn('guest_training_visitor', client.session)

    def test_verification_limits_shared_mailbox_and_failed_code(self):
        link = self.create_link()
        client = self.exchange(link)
        self.assertEqual(client.post('/api/guest/email/request/', {'email': 'bad'}, format='json').status_code, 400)
        with patch('training.views.secrets.randbelow', return_value=123456):
            self.request_code(client)
        for _ in range(5):
            self.assertEqual(client.post('/api/guest/email/verify/', {'code': '000000'}, format='json').status_code, 400)
        self.assertEqual(client.post('/api/guest/email/verify/', {'code': '123456'}, format='json').status_code, 400)
        self.assertEqual(GuestEmailChallenge.objects.get().failures, 5)
        self.assertFalse(TrainingLinkVisitor.objects.exists())
        AuthRate.objects.all().delete()
        for _ in range(5):
            self.request_code(self.exchange(link), email='shared@example.test')
        general = self.manager.post('/api/general-invitations/', {'exam': self.exam.pk}, format='json').json()
        other = APIClient()
        other.post('/api/guest/exchange/', {'token': general['url'].split('#')[1]}, format='json')
        self.assertEqual(other.post('/api/guest/email/request/', {'email': 'shared@example.test'}, format='json').status_code, 429)

    def test_payload_timing_override_no_lessons_interactive_and_unpublished_quiz(self):
        self.course.content_timing = 'after'; self.course.save()
        self.material(timing='after', access='view')
        link = self.create_link(materials='before')
        client, payload = self.enter(link)
        self.assertEqual(payload['lessons']['state'], 'open')
        self.assertEqual(payload['materials'][0]['state'], 'open')
        self.assertEqual(len(payload['quizzes']), 1)
        self.assertEqual(Invitation.objects.count(), 1)
        self.exam.published = False; self.exam.save()
        self.assertEqual(client.get('/api/guest/training/').json()['quizzes'], [])
        self.assertEqual(client.post('/api/guest/training/quiz/', {'exam': self.exam.pk}, format='json').status_code, 403)
        self.course.blocks = []; self.course.save()
        self.assertEqual(client.get('/api/guest/training/').json()['lessons']['state'], 'none')
        ScormPackage.objects.create(course=self.course, title='Interactive', version='1.2', launch_path='index.html')
        self.assertTrue(client.get('/api/guest/training/').json()['lessons']['interactive'])
        self.assertEqual(client.get('/api/guest/training/').json()['lessons']['state'], 'open')

    def test_lessons_and_materials_link_set_and_overrides_follow_all_phases(self):
        self.course.content_timing = 'after'; self.course.save()
        self.material(timing='after')
        client, _ = self.enter()
        visitor = TrainingLinkVisitor.objects.get()
        link = visitor.link
        attempt = None
        for current in ('before', 'during', 'after'):
            if current == 'during':
                attempt = self.attempt(identity=visitor.identity)
            if current == 'after':
                attempt.status = 'graded'; attempt.save()
            for override, expected in [('set', 'open' if current == 'after' else 'later'),
                                       ('always', 'open'),
                                       ('before', 'open' if current == 'before' else 'closed'),
                                       ('outside', 'during' if current == 'during' else 'open')]:
                link.materials = override; link.save()
                payload = client.get('/api/guest/training/').json()
                self.assertEqual(payload['lessons']['state'], expected)
                self.assertEqual(bool(payload['lessons']['blocks']), expected == 'open')
                if expected == 'closed':
                    self.assertEqual(payload['materials'], [])
                else:
                    self.assertEqual(payload['materials'][0]['state'], expected)

    def test_quiz_start_existing_attempt_calls_and_phase_changes(self):
        row = self.material(timing='always', access='view')
        self.course.content_timing = 'always'; self.course.save()
        link = self.create_link(materials='outside', max_attempts=2)
        client, payload = self.enter(link)
        self.assertEqual(payload['materials'][0]['state'], 'open')
        self.assertEqual(client.post('/api/guest/training/quiz/', {'exam': 999999}, format='json').status_code, 403)
        selected = client.post('/api/guest/training/quiz/', {'exam': self.exam.pk}, format='json')
        self.assertEqual(selected.status_code, 200, selected.data)
        self.assertTrue(selected.data['training'])
        started = client.post('/api/guest/exam/', {}, format='json')
        self.assertEqual(started.status_code, 200, started.data)
        during = client.get('/api/guest/training/').json()
        self.assertEqual(during['materials'][0]['state'], 'during')
        self.assertEqual(during['materials'][0]['view_url'], '')
        self.assertEqual(during['lessons']['state'], 'during')
        self.assertEqual(during['lessons']['blocks'], [])
        self.assertEqual(client.get(f'/api/guest/materials/{row.pk}/view/', HTTP_X_MATERIAL_VIEWER='1').status_code, 403)
        attempt_id = started.json()['id']
        response = client.post(f'/api/attempts/{attempt_id}/', {'answers': {str(self.exam.questions.get().pk): [1]}}, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        after = client.get('/api/guest/training/').json()
        self.assertEqual(after['lessons']['state'], 'open')
        self.assertEqual(after['materials'][0]['state'], 'open')
        self.assertEqual(client.get('/api/guest/exam/').json()['materials'][0]['state'], 'open')
        response = client.get(f'/api/guest/materials/{row.pk}/view/', HTTP_X_MATERIAL_VIEWER='1')
        self.assertEqual(response.status_code, 200); close_quietly(response)
        # The invitation retains its materials even if only that verified invitation remains in the session.
        session = client.session; session.pop('guest_training_visitor'); session.save()
        info = client.get('/api/guest/exam/').json()
        self.assertFalse(info['training'])
        self.assertTrue(info['materials'])

    def test_link_revoke_and_course_delete_preserve_attempts(self):
        for deleting in (False, True):
            with self.subTest(deleting=deleting):
                link = self.create_link()
                client, _ = self.enter(link, email=f'visitor-{deleting}@example.test')
                client.post('/api/guest/training/quiz/', {'exam': self.exam.pk}, format='json')
                started = client.post('/api/guest/exam/', {}, format='json')
                self.assertEqual(started.status_code, 200, started.data)
                inv = Invitation.objects.get(training_link_id=link['id'])
                if deleting:
                    with patch('training.lifecycle.Exam.objects.select_for_update',
                            wraps=Exam.objects.select_for_update) as lock, CaptureQueriesContext(connection) as queries:
                        deleted = self.manager.delete(self.base, {'confirm_title': self.course.title}, format='json')
                    self.assertEqual(deleted.status_code, 204, deleted.data)
                    lock.assert_called_once_with(no_key=True, of=('self',))
                    exam_reads = [i for i, query in enumerate(queries) if 'FROM "training_exam"' in query['sql']
                                  and 'ORDER BY "training_exam"."id" ASC' in query['sql']
                                  and '"training_courseassessment"' in query['sql']]
                    deletes = [i for i, query in enumerate(queries) if query['sql'].startswith('DELETE ')
                               or query['sql'].startswith('UPDATE "training_invitation"')]
                    self.assertEqual(len(exam_reads), 1)
                    self.assertTrue(deletes)
                    self.assertLess(exam_reads[0], min(deletes))
                else:
                    self.manager.post(self.base + f"links/{link['id']}/revoke/", {})
                inv.refresh_from_db()
                self.assertTrue(inv.revoked)
                if deleting:
                    self.assertIsNone(inv.training_link_id)
                self.assertEqual(Attempt.objects.get(pk=started.data['id']).invitation_id, inv.pk)
                self.assertIn(client.get('/api/guest/training/').status_code, (403, 404))
                self.assertEqual(client.get('/api/guest/exam/').status_code, 403)

    def test_deleting_link_itself_revokes_invitations(self):
        client, _ = self.enter()
        inv = Invitation.objects.get()
        TrainingLink.objects.get().delete()
        inv.refresh_from_db()
        self.assertTrue(inv.revoked)
        self.assertIsNone(inv.training_link_id)
        self.assertEqual(client.get('/api/guest/training/').status_code, 404)

    def test_csrf_and_unauthenticated_routes(self):
        link = self.create_link()
        csrf = APIClient(enforce_csrf_checks=True)
        self.assertEqual(csrf.post('/api/guest/training/exchange/', {'token': link['url'].split('#')[1]}, format='json').status_code, 403)
        self.assertEqual(APIClient().get(self.base + 'links/').status_code, 403)


class MaterialSettingsMigrationTests(TransactionTestCase):
    def test_forward_old_writers_and_reverse_with_training_challenge(self):
        before = [('training', '0033_exam_style')]
        after = [('training', '0034_material_settings')]
        executor = MigrationExecutor(connection)
        latest = executor.loader.graph.leaf_nodes()
        try:
            executor.migrate(before)
            old = executor.loader.project_state(before).apps
            user = old.get_model('training', 'User').objects.create(username='migration-material-owner')
            course = old.get_model('training', 'Course').objects.create(owner_id=user.pk, title='Legacy')
            exam = old.get_model('training', 'Exam').objects.create(owner_id=user.pk, title='Quiz')
            expiry = timezone.now() + timedelta(days=1)
            old_link = old.get_model('training', 'GeneralInvitation').objects.create(
                exam_id=exam.pk, created_by_id=user.pk, token_hash='a' * 64, expires_at=expiry)
            executor = MigrationExecutor(connection); executor.migrate(after)
            apps = executor.loader.project_state(after).apps
            self.assertEqual(apps.get_model('training', 'GeneralInvitation').objects.get(pk=old_link.pk).materials, 'none')
            self.assertEqual(apps.get_model('training', 'Course').objects.get(pk=course.pk).content_timing, 'always')
            old.get_model('training', 'CourseMaterial').objects.create(course_id=course.pk, title='Old writer')
            old.get_model('training', 'GeneralInvitation').objects.create(
                exam_id=exam.pk, created_by_id=user.pk, token_hash='b' * 64, expires_at=expiry)
            identity = apps.get_model('training', 'Identity').objects.create(key='email:migration@example.test')
            link = apps.get_model('training', 'TrainingLink').objects.create(course_id=course.pk, created_by_id=user.pk,
                token_hash='c' * 64, expires_at=expiry)
            inv = apps.get_model('training', 'Invitation').objects.create(exam_id=exam.pk, identity_id=identity.pk,
                created_by_id=user.pk, token_hash='d' * 64, expires_at=expiry, training_link_id=link.pk)
            challenge = apps.get_model('training', 'GuestEmailChallenge')
            challenge.objects.create(training_link_id=link.pk, digest='test', expires_at=expiry)
            old.get_model('training', 'GuestEmailChallenge').objects.create(invitation_id=inv.pk, digest='old', expires_at=expiry)
            with self.assertRaises(IntegrityError), transaction.atomic():
                challenge.objects.create(invitation_id=inv.pk, training_link_id=link.pk, digest='bad', expires_at=expiry)
            executor = MigrationExecutor(connection); executor.migrate(before)
            self.assertNotIn('training_traininglink', connection.introspection.table_names())
            self.assertTrue(old.get_model('training', 'Invitation').objects.get(pk=inv.pk).revoked)
            self.assertEqual(old.get_model('training', 'GuestEmailChallenge').objects.count(), 1)
        finally:
            MigrationExecutor(connection).migrate(latest)

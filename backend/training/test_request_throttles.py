"""Synthetic visitor allowances through the configured API throttles, without waiting."""
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from django.core.cache import cache
from django.test import TestCase, override_settings
from rest_framework.test import APIClient
from rest_framework.throttling import SimpleRateThrottle

from .general_invitations import personal_for_general
from .models import Course, GeneralInvitation, Identity, Invitation, TrainingLink, User
from .tests import make_exam
from .training_links import visitor_for_training


@override_settings(DEBUG=True)
class VisitorRequestThrottleTests(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.now = datetime(2026, 12, 5, 12, tzinfo=timezone.utc)
        for clock in (
            patch('django.utils.timezone.now', return_value=self.now),
            patch.object(SimpleRateThrottle, 'timer', return_value=self.now.timestamp()),
            patch.object(SimpleRateThrottle, 'THROTTLE_RATES', {'anon': '2/min', 'user': '2/min'}),
        ):
            clock.start()
            self.addCleanup(clock.stop)
        self.owner = User.objects.create_user('synthetic-throttle-owner', role='admin')
        self.exam = make_exam(self.owner)
        self.link = GeneralInvitation.objects.create(
            exam=self.exam, created_by=self.owner, token_hash='synthetic-general-throttle',
        )

    def session_client(self, **session_values):
        client = APIClient()
        session = client.session
        session.update(session_values)
        session.save()
        return client

    def general_visitor(self, email):
        inv = personal_for_general(self.link, email)
        return self.session_client(guest_invitation=str(inv.pk), guest_verified_invitation=str(inv.pk)), inv

    def assert_status(self, client, status, path='/api/auth/session/', **headers):
        response = client.get(path, **headers)
        self.assertEqual(response.status_code, status, response.data)
        if status == 429:
            self.assertGreater(int(response['Retry-After']), 0)

    def test_two_verified_visitors_of_one_general_link_have_separate_allowances(self):
        first, _ = self.general_visitor('first@example.test')
        second, _ = self.general_visitor('second@example.test')
        for _ in range(2):
            self.assert_status(first, 200, '/api/guest/exam/')
        self.assert_status(first, 429, '/api/guest/exam/')
        for _ in range(2):
            self.assert_status(second, 200, '/api/guest/exam/')
        self.assert_status(second, 429, '/api/guest/exam/')
        self.assert_status(APIClient(), 200)

    def test_same_verified_invitation_shares_its_allowance_across_sessions(self):
        first, inv = self.general_visitor('same@example.test')
        second = self.session_client(guest_invitation=str(inv.pk), guest_verified_invitation=str(inv.pk))
        self.assert_status(first, 200, '/api/guest/exam/')
        self.assert_status(second, 200, '/api/guest/exam/')
        self.assert_status(first, 429, '/api/guest/exam/')
        self.assert_status(second, 429, '/api/guest/exam/')

    def test_personal_invitation_has_its_own_allowance(self):
        identity = Identity.objects.create(key='email:personal@example.test')
        inv = Invitation.objects.create(
            exam=self.exam, identity=identity, created_by=self.owner,
            token_hash='synthetic-personal-throttle', expires_at=self.now + timedelta(days=1),
        )
        personal = self.session_client(guest_invitation=str(inv.pk))
        general, _ = self.general_visitor('general@example.test')
        for _ in range(2):
            self.assert_status(personal, 200, '/api/guest/exam/')
        self.assert_status(personal, 429, '/api/guest/exam/')
        self.assert_status(general, 200, '/api/guest/exam/')
        self.assert_status(APIClient(), 200)

    def test_training_visitors_have_separate_allowances(self):
        course = Course.objects.create(owner=self.owner, title='Synthetic training', published=True)
        link = TrainingLink.objects.create(
            course=course, created_by=self.owner, token_hash='synthetic-training-throttle',
            expires_at=self.now + timedelta(days=1),
        )
        first_visitor = visitor_for_training(link, 'training-first@example.test')
        second_visitor = visitor_for_training(link, 'training-second@example.test')
        first = self.session_client(guest_training_visitor=first_visitor.pk)
        second = self.session_client(guest_training_visitor=second_visitor.pk)
        for _ in range(2):
            self.assert_status(first, 200, '/api/guest/training/')
        self.assert_status(first, 429, '/api/guest/training/')
        for _ in range(2):
            self.assert_status(second, 200, '/api/guest/training/')
        self.assert_status(second, 429, '/api/guest/training/')
        self.assert_status(APIClient(), 200)

    def test_pending_sessions_and_sign_in_share_the_direct_peer_allowance(self):
        for name in ('guest_pending_general', 'guest_pending_invitation', 'guest_pending_training',
                     'guest_challenge', 'guest_verified_invitation'):
            with self.subTest(session_key=name):
                cache.clear()
                pending = self.session_client(**{name: 'synthetic-unverified'})
                self.assert_status(APIClient(), 200, HTTP_X_FORWARDED_FOR='192.0.2.1')
                self.assert_status(pending, 200, HTTP_X_FORWARDED_FOR='192.0.2.2')
                self.assert_status(APIClient(), 429, HTTP_X_FORWARDED_FOR='192.0.2.3')
                self.assert_status(pending, 429)
                # NUM_PROXIES=0 keeps using the direct peer, ignoring forwarded headers.
                self.assert_status(APIClient(), 200, REMOTE_ADDR='192.0.2.4')

    def test_signed_in_users_keep_their_user_allowance_and_ignore_guest_session(self):
        guest, inv = self.general_visitor('signed-in-session@example.test')
        anonymous = APIClient()
        for client in (guest, anonymous):
            for _ in range(2):
                self.assert_status(client, 200)
            self.assert_status(client, 429)
        signed_in = self.session_client(guest_invitation=str(inv.pk))
        signed_in.force_authenticate(self.owner)
        other = APIClient()
        other.force_authenticate(User.objects.create_user('synthetic-other-account'))
        for client in (signed_in, other):
            for _ in range(2):
                self.assert_status(client, 200)
            self.assert_status(client, 429)

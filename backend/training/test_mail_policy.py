"""Installation mail policy, using synthetic accounts and in-memory delivery only."""
import os
import runpy
from datetime import timedelta
from unittest.mock import MagicMock, patch

from django.conf import settings
from django.core import mail
from django.core.cache import cache
from django.core.mail import EmailMessage
from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone

from ._test_helpers import APIClient
from .mail import (
    RECIPIENT_DOMAIN_REASON,
    ConfiguredEmailBackend,
    GraphEmailBackend,
    RecipientDomainError,
    check_recipient_domains,
)
from .models import (
    Course,
    EmailCode,
    EmailQueueState,
    GuestEmailChallenge,
    OutboundEmail,
    TrainingLink,
    User,
)
from .notifications import (
    claim_next,
    deliver,
    deliver_queued,
    record_outcome,
    sanitized_error,
)
from .tests import make_exam


class MailDomainParsingTests(SimpleTestCase):
    def test_environment_is_normalized_once(self):
        for raw, expected in (("", []), (" , @ , ", []),
                              (" EXAMPLE.com, , @Other.EXAMPLE, @ example.org ,",
                               ["example.com", "other.example", "example.org"])):
            with self.subTest(raw=raw), patch.dict(os.environ, EMAIL_ALLOWED_DOMAINS=raw):
                parsed = runpy.run_path(str(settings.BASE_DIR / 'config' / 'settings.py'))
                self.assertEqual(parsed['EMAIL_ALLOWED_DOMAINS'], expected)

    @override_settings(EMAIL_ALLOWED_DOMAINS=[])
    def test_empty_setting_does_not_even_parse(self):
        with patch('training.mail.policy.default') as parser:
            check_recipient_domains(['unparsed', 'a@any.example'])
        parser.header_factory.assert_not_called()

    def test_explicit_transports_use_the_gate_only_when_restricted(self):
        for backend in ('django.core.mail.backends.smtp.EmailBackend',
                        'django.core.mail.backends.filebased.EmailBackend',
                        'training.mail.GraphEmailBackend', 'training.mail.ConfiguredEmailBackend'):
            for domains in ('', 'example.com'):
                with self.subTest(backend=backend, domains=domains), patch.dict(
                        os.environ, EMAIL_BACKEND=backend, EMAIL_ALLOWED_DOMAINS=domains):
                    parsed = runpy.run_path(str(settings.BASE_DIR / 'config' / 'settings.py'))
                    self.assertEqual(parsed['EMAIL_BACKEND'],
                        'training.mail.ConfiguredEmailBackend' if domains else backend)
                    self.assertEqual(parsed['EMAIL_TRANSPORT_BACKEND'], backend)


@override_settings(EMAIL_ALLOWED_DOMAINS=['example.com'], EMAIL_SERVER=True,
                   EMAIL_BACKEND='training.mail.ConfiguredEmailBackend')
class ExplicitTransportPolicyTests(TestCase):
    def test_selected_transport_and_graph_configuration_survive_wrapping(self):
        from .runtime_settings import mail_config
        for backend, provider in (('training.mail.GraphEmailBackend', 'graph'),
                                 ('django.core.mail.backends.locmem.EmailBackend', 'smtp'),
                                 ('training.mail.ConfiguredEmailBackend', 'smtp')):
            with self.subTest(backend=backend), override_settings(EMAIL_TRANSPORT_BACKEND=backend):
                config = mail_config()
                expected = 'django.core.mail.backends.smtp.EmailBackend' if backend.endswith('ConfiguredEmailBackend') else backend
                self.assertEqual((config['backend'], config['provider']), (expected, provider))

    @override_settings(EMAIL_TRANSPORT_BACKEND='django.core.mail.backends.locmem.EmailBackend')
    def test_wrapped_transport_cannot_send_to_disallowed_domain(self):
        connection = mail.get_connection()
        with patch('django.core.mail.get_connection') as inner:
            with self.assertRaises(RecipientDomainError):
                mail.send_mail('Synthetic', 'Synthetic message', 'sender@example.com',
                               ['a@outside.example'], connection=connection)
            inner.assert_not_called()
        self.assertEqual(mail.send_mail('Synthetic', 'Synthetic message', 'sender@example.com', ['a@example.com']), 1)
        self.assertEqual(mail.outbox[-1].to, ['a@example.com'])


@override_settings(EMAIL_ALLOWED_DOMAINS=['example.com'])
class TransportDomainTests(SimpleTestCase):
    def setUp(self):
        self.graph = GraphEmailBackend(tenant_id='11111111-1111-1111-1111-111111111111',
            client_id='22222222-2222-2222-2222-222222222222', client_secret='synthetic-secret',
            sender='sender@example.com')
        self.graph._opener = MagicMock()
        self.graph._opener.open.return_value.__enter__.return_value.status = 202
        self.msal = patch('training.mail.msal.ConfidentialClientApplication').start()
        self.msal.return_value.acquire_token_for_client.return_value = {'access_token': 'synthetic-token'}
        self.config = patch('training.runtime_settings.mail_config', return_value={
            'server': True, 'backend': 'django.core.mail.backends.locmem.EmailBackend'}).start()
        self.connection = patch('django.core.mail.get_connection').start()
        self.connection.return_value.send_messages.return_value = 1
        self.addCleanup(patch.stopall)

    def message(self, **changes):
        return EmailMessage(**({"subject": 'Training', "body": 'Synthetic',
            "from_email": 'sender@example.com', "to": ['learner@example.com']} | changes))

    def test_both_transports_preflight_whole_batch_before_connections_or_tokens(self):
        for backend in (self.graph, ConfiguredEmailBackend()):
            for field in ('to', 'cc', 'bcc'):
                for address in ('a@outside.example', 'a@sub.example.com', 'invalid', '',
                                'a@@example.com', 'Name <a@example.com', 'a@example.com extra',
                                'a@example.com, b@outside.example', 'group:a@example.com;',
                                'a@example.com\r\nBcc: b@outside.example', None):
                    with self.subTest(backend=type(backend).__name__, field=field, address=address):
                        # Use a generator too: no partial delivery before a later refusal.
                        messages = iter([self.message(), self.message(**{field: [address]})])
                        with self.assertRaisesRegex(RecipientDomainError, RECIPIENT_DOMAIN_REASON):
                            backend.send_messages(messages)
                        self.msal.assert_not_called()
                        self.graph._opener.open.assert_not_called()
                        self.config.assert_not_called()
                        self.connection.assert_not_called()

    def test_allowed_display_name_and_mixed_case_pass_in_all_envelope_fields(self):
        message = self.message(to=['Name <a@EXAMPLE.COM>'], cc=['c@example.com'], bcc=['b@example.com'])
        self.assertEqual(self.graph.send_messages([message]), 1)
        self.assertEqual(ConfiguredEmailBackend().send_messages([message]), 1)
        self.assertEqual(self.graph._opener.open.call_count, 1)
        self.connection.return_value.send_messages.assert_called_once_with([message])

    def test_recipient_header_overrides_cannot_bypass_the_gate(self):
        for backend in (self.graph, ConfiguredEmailBackend()):
            for field in ('To', 'Cc', 'Bcc', 'bCc'):
                for value in ('Other <a@outside.example>', 'a@example.com, b@outside.example', 'invalid'):
                    with self.subTest(backend=type(backend).__name__, field=field, value=value):
                        with self.assertRaises(RecipientDomainError):
                            backend.send_messages([self.message(), self.message(headers={field: value})])
                        self.msal.assert_not_called()
                        self.graph._opener.open.assert_not_called()
                        self.connection.assert_not_called()

    def test_allowed_recipient_header_lists_pass(self):
        message = self.message(headers={'To': 'Name <a@example.com>, b@EXAMPLE.COM',
                                       'Cc': 'c@example.com', 'Bcc': 'b@example.com'})
        self.assertEqual(self.graph.send_messages([message]), 1)
        self.assertEqual(ConfiguredEmailBackend().send_messages([message]), 1)

    def test_silent_transport_cannot_hide_a_policy_refusal(self):
        for backend in (self.graph, ConfiguredEmailBackend(fail_silently=True)):
            backend.fail_silently = True
            with self.assertRaises(RecipientDomainError):
                backend.send_messages([self.message(bcc=['b@outside.example'])])
        self.msal.assert_not_called()
        self.connection.assert_not_called()

    def test_stored_smtp_and_graph_are_never_constructed_for_refused_mail(self):
        with patch('django.core.mail.backends.smtp.EmailBackend') as smtp, \
                patch('training.mail.GraphEmailBackend') as graph:
            for provider in ('smtp', 'graph'):
                self.config.return_value = {'server': False, 'provider': provider, 'configured': True}
                with self.assertRaises(RecipientDomainError):
                    ConfiguredEmailBackend().send_messages([self.message(to=['a@outside.example'])])
            smtp.assert_not_called()
            graph.assert_not_called()

    @override_settings(EMAIL_ALLOWED_DOMAINS=[], ENVIRONMENT_LABEL='')
    def test_empty_policy_preserves_transport_subjects_and_any_domain(self):
        message = self.message(to=['a@any.example'])
        self.assertEqual(self.graph.send_messages([message]), 1)
        self.assertEqual(ConfiguredEmailBackend().send_messages([message]), 1)
        self.assertEqual(message.subject, 'Training')


@override_settings(DEBUG=True, EMAIL_BACKEND='training.mail.ConfiguredEmailBackend',
                   EMAIL_SERVER=True, EMAIL_TRANSPORT_BACKEND='django.core.mail.backends.locmem.EmailBackend',
                   DEFAULT_FROM_EMAIL='sender@example.com',
                   EMAIL_ALLOWED_DOMAINS=['example.com'], ENVIRONMENT_LABEL='',
                   EMAIL_NOTIFICATIONS_ENABLED=True, EMAIL_QUEUE_BATCH=20, EMAIL_DAILY_LIMIT=5000)
class MailPolicyFlowTests(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        # Exercise real configuration and the owned gate, with locmem as transport.
        patch('training.notifications.sleep').start()
        self.addCleanup(patch.stopall)
        mail.get_connection('django.core.mail.backends.locmem.EmailBackend')
        self.admin = User.objects.create_user('policy-admin', email='admin@outside.example', role='admin')
        self.user = User.objects.create_user('policy-learner', email='learner@outside.example')
        self.client = APIClient()
        self.client.force_authenticate(self.admin)
        self.state = EmailQueueState.objects.create(pk=1, accepted_total=8, consecutive_failures=3,
            last_error='delivery result unknown', paused_until=None)

    def health(self):
        return EmailQueueState.objects.values().get(pk=1)

    def queued(self, address):
        return OutboundEmail.objects.create(kind='assignment', recipient_user=self.user, to_email=address,
            subject='Synthetic training', body_text='Synthetic message', body_html='<p>Synthetic</p>')

    def guest(self):
        exam = make_exam(self.admin)
        invitation = self.client.post('/api/invitations/issue/', {
            'exam': exam.pk, 'key': self.user.email, 'require_email_verification': True,
        }, format='json')
        self.assertEqual(invitation.status_code, 201, invitation.data)
        self.client.force_authenticate(None)
        result = self.client.post('/api/guest/exchange/', {
            'token': invitation.data['url'].split('#')[1]}, format='json')
        self.assertEqual(result.status_code, 200, result.data)

    def assert_cancelled(self, kind):
        row = OutboundEmail.objects.get(kind=kind)
        self.assertEqual((row.status, row.last_error, row.sent_at),
                         ('cancelled', RECIPIENT_DOMAIN_REASON, None))
        self.assertFalse(mail.outbox)
        return row

    def test_queue_cancels_before_claim_and_continues_batch_without_retry(self):
        refused = self.queued(self.user.email)
        allowed = self.queued('a@example.com')
        before = self.health()
        self.assertEqual(deliver_queued(), 1)
        refused.refresh_from_db()
        allowed.refresh_from_db()
        self.assertEqual((refused.status, refused.last_error, refused.attempts),
                         ('cancelled', RECIPIENT_DOMAIN_REASON, 0))
        self.assertEqual((allowed.status, allowed.attempts), ('sent', 1))
        self.assertEqual([m.to for m in mail.outbox], [['a@example.com']])
        self.assertEqual(self.health(), before | {"accepted_total": 9, "consecutive_failures": 0,
                                                     "last_error": '', "paused_until": None})
        self.assertEqual(deliver_queued(), 0)
        refused.refresh_from_db()
        self.assertEqual(refused.attempts, 0)

    def test_preclaim_cancellation_does_not_touch_existing_health(self):
        self.queued(self.user.email)
        before = self.health()
        row = claim_next()
        self.assertEqual(row.status, 'cancelled')
        self.assertEqual(self.health(), before)
        self.assertFalse(mail.outbox)

    def test_last_gate_refusal_releases_claim_and_does_not_end_batch(self):
        row = self.queued(self.user.email)
        before = self.health()
        with override_settings(EMAIL_ALLOWED_DOMAINS=[]):
            row = claim_next()
        transport = mail.get_connection()
        try:
            self.assertFalse(deliver(row, transport))
        finally:
            transport.close()
        self.assertEqual(self.health(), before)
        self.assert_cancelled('assignment')

    def test_sign_in_refusal_preserves_private_response_and_deletes_code(self):
        before = self.health()
        self.client.force_authenticate(None)
        result = self.client.post('/api/auth/email/request/', {'email': self.user.email}, format='json')
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.data['detail'],
            'If an administrator has created an account for this email, you will receive a sign-in code.')
        self.assertFalse(EmailCode.objects.exists())
        row = self.assert_cancelled('sign_in_code')
        self.assertEqual((row.subject, row.body_text, row.body_html, row.context), ('', '', '', {}))
        self.assertEqual(self.health(), before)
        absent = self.client.post('/api/auth/email/request/', {'email': 'absent@outside.example'}, format='json')
        self.assertEqual(absent.data, result.data)

    def test_guest_refusal_reports_restriction_and_deletes_challenge(self):
        self.guest()
        before = self.health()
        result = self.client.post('/api/guest/email/request/', {}, format='json')
        self.assertEqual(result.status_code, 403, result.data)
        self.assertEqual(result.data['detail'], 'Only example.com email addresses are accepted.')
        self.assertFalse(GuestEmailChallenge.objects.exists())
        self.assertNotIn('guest_challenge', self.client.session)
        row = self.assert_cancelled('guest_verification')
        self.assertEqual((row.subject, row.body_text, row.body_html, row.context), ('', '', '', {}))
        self.assertEqual(self.health(), before)

    def public_guest(self, kind):
        if kind == 'general':
            exam = make_exam(self.admin)
            link = self.client.post('/api/general-invitations/', {'exam': exam.pk}, format='json')
            self.assertEqual(link.status_code, 201, link.data)
            token = link.data['url'].split('#')[1]
            endpoint = '/api/guest/exchange/'
        else:
            from .services import hash_token
            from .training_links import training_token
            course = Course.objects.create(title='Synthetic training', owner=self.admin, published=True)
            link = TrainingLink.objects.create(course=course, created_by=self.admin,
                token_hash='synthetic-unused-hash', expires_at=timezone.now() + timedelta(days=1))
            token = training_token(link)
            link.token_hash = hash_token(token)
            link.save(update_fields=['token_hash'])
            endpoint = '/api/guest/training/exchange/'
        client = APIClient()
        result = client.post(endpoint, {'token': token}, format='json')
        self.assertEqual(result.status_code, 200, result.data)
        return client

    def test_general_and_training_guest_refusals_have_no_usable_challenge(self):
        """A typed address is refused when it is entered: no challenge, no mail, no log row, no rate count."""
        from .models import AuthRate
        before = self.health()
        for kind in ('general', 'training'):
            for label, sentence in (('', 'Only example.com email addresses are accepted.'),
                                    ('Dev Server (Testing Purpose)',
                                     'Dev Server (Testing Purpose): only example.com email addresses are accepted.')):
                with self.subTest(kind=kind, label=label), override_settings(ENVIRONMENT_LABEL=label):
                    client = self.public_guest(kind)
                    rates = AuthRate.objects.count()
                    for address in (self.user.email, 'Learner@Sub.Example.com'):
                        result = client.post('/api/guest/email/request/', {'email': address}, format='json')
                        self.assertEqual(result.status_code, 400, result.data)
                        self.assertEqual([str(item) for item in result.data], [sentence])
                    self.assertFalse(GuestEmailChallenge.objects.exists())
                    self.assertNotIn('guest_challenge', client.session)
                    self.assertFalse(mail.outbox)
                    self.assertEqual(AuthRate.objects.count(), rates)
        self.assertFalse(OutboundEmail.objects.exists())
        self.assertEqual(self.health(), before)

    def test_general_guest_with_an_allowed_address_receives_the_code(self):
        client = self.public_guest('general')
        result = client.post('/api/guest/email/request/', {'email': 'Learner@Example.com'}, format='json')
        self.assertEqual(result.status_code, 200, result.data)
        self.assertEqual([message.to for message in mail.outbox], [['learner@example.com']])
        self.assertEqual(list(OutboundEmail.objects.values_list('kind', 'status')), [('guest_verification', 'sent')])

    @override_settings(EMAIL_ALLOWED_DOMAINS=['outside.example'], ENVIRONMENT_LABEL='Testing')
    def test_training_guest_subject_is_labelled(self):
        from .i18n import translate
        from .runtime_settings import verification_brand
        client = self.public_guest('training')
        result = client.post('/api/guest/email/request/', {'email': self.user.email}, format='json')
        self.assertEqual(result.status_code, 200, result.data)
        self.assertEqual(mail.outbox[-1].subject, '[Testing] ' +
            translate('{organization} training verification', organization=verification_brand(), locale='en'))
        self.assertEqual(OutboundEmail.objects.get().subject, '')

    def test_test_email_refusal_reports_reason_without_changing_health(self):
        before = self.health()
        result = self.client.post('/api/email/test/', {}, format='json')
        self.assertEqual(result.status_code, 503)
        self.assertEqual(result.data, {"accepted": False, "error": RECIPIENT_DOMAIN_REASON,
                                           "detail": RECIPIENT_DOMAIN_REASON})
        self.assert_cancelled('test')
        self.assertEqual(self.health(), before)

    def test_refusal_does_not_create_queue_state_or_clear_a_pause(self):
        EmailQueueState.objects.all().delete()
        record_outcome(RecipientDomainError())
        self.assertFalse(EmailQueueState.objects.exists())
        EmailQueueState.objects.create(pk=1, accepted_total=8, consecutive_failures=3,
            last_error='delivery result unknown', paused_until=timezone.now() + timedelta(minutes=5))
        before = self.health()
        self.client.post('/api/email/test/', {}, format='json')
        self.assertEqual(self.health(), before)
        self.assertEqual(sanitized_error(RecipientDomainError()), RECIPIENT_DOMAIN_REASON)

    def send_sign_in(self):
        self.client.force_authenticate(None)
        result = self.client.post('/api/auth/email/request/', {'email': self.user.email}, format='json')
        self.assertEqual(result.status_code, 200, result.data)
        self.assertTrue(EmailCode.objects.exists())
        return OutboundEmail.objects.get(kind='sign_in_code')

    def send_guest(self):
        self.guest()
        result = self.client.post('/api/guest/email/request/', {}, format='json')
        self.assertEqual(result.status_code, 200, result.data)
        self.assertTrue(GuestEmailChallenge.objects.exists())
        return OutboundEmail.objects.get(kind='guest_verification')

    @override_settings(EMAIL_ALLOWED_DOMAINS=[], ENVIRONMENT_LABEL='',
                       EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
    def test_queue_empty_policy_delivers_any_domain_without_label(self):
        row = self.queued(self.user.email)
        self.assertEqual(deliver_queued(), 1)
        row.refresh_from_db()
        self.assertEqual(mail.outbox[-1].subject, row.subject)
        self.assertEqual(row.status, 'sent')

    @override_settings(EMAIL_ALLOWED_DOMAINS=[], ENVIRONMENT_LABEL='',
                       EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
    def test_sign_in_empty_policy_delivers_any_domain_without_label(self):
        self.send_sign_in()
        from .i18n import translate
        from .runtime_settings import verification_brand
        self.assertEqual(mail.outbox[-1].subject,
            translate('{organization} sign-in code', organization=verification_brand(), locale='en'))
        self.assertEqual(mail.outbox[-1].to, [self.user.email])

    @override_settings(EMAIL_ALLOWED_DOMAINS=[], ENVIRONMENT_LABEL='',
                       EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
    def test_guest_empty_policy_delivers_any_domain_without_label(self):
        self.send_guest()
        from .i18n import translate
        from .runtime_settings import verification_brand
        self.assertEqual(mail.outbox[-1].subject,
            translate('{organization} exam verification', organization=verification_brand(), locale='en'))
        self.assertEqual(mail.outbox[-1].to, [self.user.email])

    @override_settings(EMAIL_ALLOWED_DOMAINS=['outside.example'], ENVIRONMENT_LABEL='Testing')
    def test_label_on_queue_and_test_mail_preserves_stored_subjects(self):
        row = self.queued(self.user.email)
        self.assertEqual(deliver_queued(), 1)
        row.refresh_from_db()
        self.assertEqual(mail.outbox[-1].subject, '[Testing] ' + row.subject)
        self.assertEqual(row.subject, 'Synthetic training')
        result = self.client.post('/api/email/test/', {}, format='json')
        self.assertEqual(result.status_code, 200)
        test_row = OutboundEmail.objects.get(kind='test')
        self.assertEqual(mail.outbox[-1].subject, '[Testing] ' + test_row.subject)
        self.assertFalse(test_row.subject.startswith('[Testing]'))

    @override_settings(EMAIL_ALLOWED_DOMAINS=['outside.example'], ENVIRONMENT_LABEL='Testing')
    def test_label_on_sign_in_mail_keeps_metadata_subject_unchanged(self):
        row = self.send_sign_in()
        self.assertTrue(mail.outbox[-1].subject.startswith('[Testing] '))
        self.assertEqual(row.subject, '')

    @override_settings(EMAIL_ALLOWED_DOMAINS=['outside.example'], ENVIRONMENT_LABEL='Testing')
    def test_label_on_guest_mail_keeps_metadata_subject_unchanged(self):
        row = self.send_guest()
        self.assertTrue(mail.outbox[-1].subject.startswith('[Testing] '))
        self.assertEqual(row.subject, '')

    def test_readiness_reports_active_and_inactive_restriction(self):
        from .readiness import deployment_readiness
        entries = lambda: [c for c in deployment_readiness()['checks'] if c['key'] == 'email_allowed_domains']
        with override_settings(EMAIL_ALLOWED_DOMAINS=['example.com', 'example.org']):
            self.assertEqual([(c['label'], c['status'], c['detail']) for c in entries()],
                             [('Email recipient domains', 'ready', 'Email is delivered only to: example.com, example.org.')])
        # An unrestricted installation's readiness list is unchanged.
        with override_settings(EMAIL_ALLOWED_DOMAINS=[]):
            self.assertEqual(entries(), [])

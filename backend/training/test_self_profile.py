import re
from datetime import timedelta
from unittest.mock import patch

from django.core import mail
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from .brand import BRAND
from .models import AuditEvent, Course, EmailCode, Identity, OutboundEmail, User
from .services import identity_for_user


@override_settings(
    EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend', EMAIL_ALLOWED_DOMAINS=[],
    PASSWORD_SIGN_IN=True, ENTRA_TENANT_ID='', ENTRA_CLIENT_ID='', ENTRA_CLIENT_SECRET='',
    GOOGLE_CLIENT_ID='', GOOGLE_CLIENT_SECRET='', AUTH_ACCOUNT_LIMIT=100, AUTH_NETWORK_LIMIT=100,
)
class SelfProfileTests(TestCase):
    def setUp(self):
        self.person = User.objects.create_user('local-profile',email='before@example.test',display_name='Before')
        self.identity = identity_for_user(self.person)
        self.client = APIClient()
        self.client.force_login(self.person)
        self.url = '/api/auth/profile/'
        self.new = 'after@example.test'
        brand = patch.dict(BRAND, managed_identity=False)
        brand.start()
        self.addCleanup(brand.stop)

    def request_change(self, **kw):
        return self.client.post(self.url + 'email/request/', {'email':self.new, **kw}, format='json')

    def verify(self, data, client=None):
        return (client or self.client).post(self.url + 'email/verify/', data, format='json')

    def codes(self):
        values = {m.to[0]:re.search(r'\b\d{6}\b',m.body)[0] for m in mail.outbox}
        return {'current_code':values.get(self.person.email,''),'code':values[self.new]}

    def test_name_and_explicit_zone_survive_enrollment_without_granting_department_or_role(self):
        response = self.client.patch(self.url,{'display_name':'林學員','time_zone':'Asia/Taipei'},format='json')
        self.assertEqual(response.status_code,200)
        self.assertEqual(response.data['user']['time_zone'],'Asia/Taipei')
        self.identity.refresh_from_db()
        self.assertEqual(self.identity.label,'林學員')
        for data in [{'time_zone':'Not/AZone'}, {'department':'HR'}, {'role':'admin'}, {'email':self.new},
                     {'employee_id':'unsafe'}, {'display_name':'   '}, {'password':'x'}]:
            self.assertEqual(self.client.patch(self.url,data,format='json').status_code,400)
        course = Course.objects.create(title='Practice',published=True,owner=self.person)
        self.assertEqual(self.client.post(f'/api/courses/{course.pk}/enroll/',{'time_zone':'America/New_York'},format='json').status_code,200)
        self.person.refresh_from_db()
        self.assertEqual(self.person.time_zone,'Asia/Taipei')
        self.assertEqual(self.client.get('/api/auth/session/').data['user']['time_zone'],'Asia/Taipei')
        self.client.patch(self.url,{'time_zone':''},format='json')
        self.person.refresh_from_db()
        self.assertFalse(self.person.time_zone_pinned)
        self.assertEqual(self.person.time_zone,'')

    def test_managed_people_can_change_time_zone_but_not_identity(self):
        for field,value in [('entra_subject','external'),('google_subject','external'),('directory_seen_at', timezone.now())]:
            User.objects.filter(pk=self.person.pk).update(**{field:value})
            self.assertFalse(self.client.get(self.url).data['user']['can_edit_name'])
            self.assertEqual(self.client.patch(self.url,{'display_name':'new'},format='json').status_code,403)
            self.assertEqual(self.request_change().status_code,403)
            self.assertEqual(self.client.patch(self.url,{'time_zone':'Asia/Taipei'},format='json').status_code,200)
            User.objects.filter(pk=self.person.pk).update(**{field:None})
        with patch.dict(BRAND,managed_identity=True):
            self.assertEqual(self.request_change().status_code,403)
            self.assertFalse(self.client.get(self.url).data['user']['can_edit_name'])
        with self.settings(ENTRA_TENANT_ID='tenant'):
            self.assertEqual(self.request_change().status_code,403)
        self.assertEqual(len(mail.outbox),0)

    def test_verified_change_rotates_identity_alias_not_history_and_purges_login_codes(self):
        old = self.person.email
        for email in [old,self.new]:
            EmailCode.objects.create(email=email,digest='unrelated',expires_at=timezone.now()+timedelta(minutes=1))
        queued = OutboundEmail.objects.create(kind='assignment',recipient_user=self.person,to_email=old,body_text='Draft')
        self.assertEqual(self.request_change(email=self.new.upper()).status_code,200)
        self.assertEqual(len(mail.outbox),2)
        self.person.refresh_from_db()
        self.assertEqual(self.person.email,old)
        codes = self.codes()
        self.assertEqual(self.verify({'code':codes['code']}).status_code,400)
        other = APIClient()
        other.force_login(self.person)
        self.assertEqual(self.verify(codes,other).status_code,400)
        response = self.verify(codes)
        self.assertEqual(response.status_code,200)
        self.assertEqual(response.data['user']['email'],self.new)
        self.assertEqual(self.verify(codes).status_code,400)
        self.person.refresh_from_db()
        self.identity.refresh_from_db()
        self.assertEqual(identity_for_user(self.person).pk,self.identity.pk)
        self.assertEqual(self.identity.key,'email:' + self.new)
        self.assertFalse(Identity.objects.filter(key='email:' + old).exists())
        self.assertFalse(EmailCode.objects.exists())
        queued.refresh_from_db()
        self.assertEqual(queued.to_email,self.new)
        self.assertEqual(AuditEvent.objects.filter(action='user.email_changed').count(),1)
        for row in OutboundEmail.objects.filter(kind='profile_email_code'):
            self.assertEqual((row.body_text,row.body_html),('',''))

    def test_duplicate_or_guest_destination_and_delivery_failures_fail_closed(self):
        existing = User.objects.create_user('taken',email=self.new)
        self.assertEqual(self.request_change().status_code,400)
        existing.delete()
        bound = Identity.objects.create(key='email:'+self.new,label='Guest')
        self.assertEqual(self.request_change().status_code,400)
        bound.delete()
        with self.settings(EMAIL_ALLOWED_DOMAINS=['other.test']):
            self.assertEqual(self.request_change().status_code,400)
        self.assertEqual(len(mail.outbox),0)
        with patch('training.profile.send_mail',return_value=0):
            self.assertEqual(self.request_change().status_code,503)
        self.assertEqual(self.verify({'code':'000000','current_code':'000000'}).status_code,400)
        self.assertEqual(self.request_change().status_code,200)
        codes = self.codes()
        User.objects.create_user('later',email=self.new)
        self.assertEqual(self.verify(codes).status_code,400)
        self.person.refresh_from_db()
        self.assertEqual(self.person.email,'before@example.test')

    def test_challenge_expires_or_locks_after_five_failures_and_rechecks_managed_policy(self):
        from .models import ProfileEmailChange
        self.assertEqual(self.request_change().status_code,200)
        codes = self.codes()
        wrong = {**codes,'code':'000001' if codes['code']=='000000' else '000000'}
        for _ in range(5):
            self.assertEqual(self.verify(wrong).status_code,400)
        self.assertEqual(self.verify(codes).status_code,400)
        self.assertEqual(self.request_change().status_code,200)
        ProfileEmailChange.objects.update(expires_at=timezone.now()-timedelta(seconds=1))
        self.assertEqual(self.verify(self.codes()).status_code,400)
        self.assertEqual(self.request_change().status_code,200)
        User.objects.filter(pk=self.person.pk).update(google_subject='managed')
        self.assertEqual(self.verify(self.codes()).status_code,403)

    def test_first_mailbox_needs_local_password_and_new_mailbox_proof(self):
        self.person.email = ''
        self.person.set_password('For-test-only-445')
        self.person.save()
        self.identity.key='account:local-profile'
        self.identity.save()
        self.client.force_login(self.person)
        self.assertEqual(self.request_change().status_code,400)
        self.assertEqual(self.request_change(current_password='For-test-only-445').status_code,200)
        self.assertEqual(len(mail.outbox),1)
        self.assertEqual(self.verify(self.codes()).status_code,200)
        self.identity.refresh_from_db()
        self.assertEqual(self.identity.key,'account:local-profile')

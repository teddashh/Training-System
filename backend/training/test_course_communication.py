from datetime import timedelta
from uuid import uuid4

from django.core import mail
from django.db import IntegrityError, connection, transaction
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from rest_framework.test import APIClient

from .models import (
    AnnouncementReceipt,
    Course,
    CourseAnnouncement,
    CourseSession,
    DiscussionPost,
    EmailQueueState,
    Enrollment,
    OutboundEmail,
    User,
)
from .notifications import claim_next, deliver
from .test_notifications import TEST_SETTINGS


class CourseAudience(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user('owner', role='instructor', display_name='Instructor')
        self.member = User.objects.create_user('member', display_name='Operator', email='member@example.test')
        self.peer = User.objects.create_user('peer', display_name='Teammate', email='peer@example.test')
        self.outsider = User.objects.create_user('outsider', role='instructor', is_staff=True)
        self.course = Course.objects.create(title='Orientation', owner=self.owner, published=True, blocks=[
            {'type': 'heading', 'text': 'Check in'}, {'type': 'text', 'text': 'Arrive early.'},
        ])
        self.other = Course.objects.create(title='Other', owner=self.outsider, published=True)
        self.enrollment = Enrollment.objects.create(user=self.member, course=self.course, status='approved')
        self.second = Enrollment.objects.create(user=self.peer, course=self.course, status='approved')
        self.url = f'/api/courses/{self.course.pk}/'
        self.client = APIClient()
        self.client.force_authenticate(self.member)

    def switch(self, user):
        self.client.force_authenticate(user)

    def post(self, action, **data):
        return self.client.post(self.url + 'discussion/', {'action': action, **data}, format='json')

    def sessions(self):
        self.course.delivery_mode = 'scheduled'
        self.course.save(update_fields=['delivery_mode'])
        now = timezone.now()
        result = []
        for i, enrollment in enumerate([self.enrollment, self.second]):
            session = CourseSession.objects.create(course=self.course, title=f'Group {i}', starts_at=now + timedelta(days=i+1),
                                                   ends_at=now + timedelta(days=i+2))
            enrollment.session = session
            enrollment.save(update_fields=['session'])
            result.append(session)
        return result


class SchemaTests(CourseAudience):
    def test_publication_retry_and_receipt_uniqueness_and_course_cleanup(self):
        post = DiscussionPost.objects.create(course=self.course, author=self.member, subject='One', body='Test')
        self.assertFalse(post.hidden)
        data = {'course': self.course, 'author': self.owner, 'subject': 'Alert', 'body': 'New',
                'request_id': uuid4()}
        notice = CourseAnnouncement.objects.create(**data)
        with self.assertRaises(IntegrityError), transaction.atomic():
            CourseAnnouncement.objects.create(**data)
        AnnouncementReceipt.objects.create(announcement=notice, enrollment=self.enrollment)
        with self.assertRaises(IntegrityError), transaction.atomic():
            AnnouncementReceipt.objects.create(announcement=notice, enrollment=self.enrollment)
        self.course.delete()
        self.assertFalse(AnnouncementReceipt.objects.exists())
        self.assertFalse(CourseAnnouncement.objects.exists())
        self.assertFalse(DiscussionPost.objects.exists())


class DiscussionTests(CourseAudience):
    def feed(self, **params):
        return self.client.get(self.url + 'discussion/', params)

    def test_anonymous_topics_and_replies_moderation_and_no_identity_leaks(self):
        posted = self.post('post', subject='PPE', body='Where to find it?', anonymous=True)
        self.assertEqual(posted.status_code, 201, posted.data)
        topic = posted.data['id']
        self.switch(self.peer)
        page = self.feed()
        self.assertEqual(page.status_code, 200)
        self.assertIsNone(page.data['items'][0]['author'])
        self.assertNotIn('Operator', page.content.decode())
        self.assertNotIn('member@example.test', page.content.decode())
        reply = self.post('reply', parent=topic, body='Try reception', anonymous=True)
        self.assertEqual(reply.status_code, 201)
        response = self.feed(thread=topic)
        self.assertEqual(response.data['thread']['subject'], 'PPE')
        self.assertIsNone(response.data['items'][0]['author'])
        self.assertEqual(self.feed().data['items'][0]['replies'], 1)
        self.assertEqual(self.post('moderate', id=topic, hidden=True).status_code, 403)
        self.switch(self.owner)
        self.assertTrue(self.feed().data['manage'])
        self.assertIsNone(self.feed().data['items'][0]['author'])
        self.assertEqual(self.post('moderate', id=reply.data['id'], hidden=True).status_code, 200)
        self.switch(self.member)
        self.assertEqual(self.feed(thread=topic).data['items'], [])
        self.assertEqual(self.feed().data['items'][0]['replies'], 0)
        self.switch(self.owner)
        self.assertTrue(self.feed(thread=topic).data['items'][0]['hidden'])
        self.post('moderate', id=reply.data['id'], hidden=False)
        self.post('moderate', id=topic, hidden=True)
        self.switch(self.peer)
        self.assertFalse(self.feed().data['items'])
        self.assertEqual(self.feed(thread=topic).status_code, 404)
        self.assertEqual(self.post('reply', parent=topic, body='Hidden').status_code, 404)
        self.switch(self.owner)
        self.post('moderate', id=topic, hidden=False)
        self.switch(self.peer)
        self.assertEqual(self.feed(thread=topic).data['items'][0]['body'], 'Try reception')

    def test_section_tracks_current_content_and_respects_timed_access(self):
        module = self.feed().data['modules'][0]['id']
        page = self.post('post', module=module, subject='Rules', body='Can I post here?')
        self.assertEqual(page.status_code, 201)
        self.assertEqual(self.feed().data['items'], [])
        self.assertEqual(self.feed(module=module).data['items'][0]['author'], 'Operator')
        self.sessions()
        self.assertFalse(self.feed().data['modules'])
        self.assertEqual(self.feed(thread=page.data['id']).status_code, 404)
        self.assertEqual(self.post('reply', parent=page.data['id'], body='Outside hours').status_code, 404)
        self.switch(self.owner)
        self.assertEqual(self.feed(thread=page.data['id']).status_code, 200)
        self.course.blocks[0]['text'] = 'Revised'
        self.course.save(update_fields=['blocks'])
        self.assertEqual(self.feed(module=module).status_code, 400)
        self.assertEqual(self.post('post', module=module, subject='Old', body='Stale').status_code, 400)
        self.assertEqual(self.feed(thread=page.data['id']).status_code, 404)

    def test_restricted_admission_guests_malformed_data_and_cross_course_scope(self):
        self.switch(self.outsider)
        self.assertEqual(self.feed().status_code, 403)
        self.assertEqual(self.post('post', subject='Cross', body='Unauthorized').status_code, 403)
        other = DiscussionPost.objects.create(course=self.other, author=self.outsider, subject='Private', body='Other')
        self.switch(self.owner)
        self.assertEqual(self.post('moderate', id=other.pk, hidden=True).status_code, 404)
        self.assertEqual(self.feed(thread=other.pk).status_code, 404)
        self.switch(self.member)
        self.assertEqual(self.post('reply', parent=other.pk, body='Out of scope').status_code, 404)
        for params in [{'body': ' '}, {'module': '0000'}, {'author': 123}, {'body': 'X' * 5001}, {'anonymous': 'junk'}]:
            self.assertEqual(self.post('post', **{'subject': 'Hi', 'body': 'Valid', **params}).status_code, 400)
        for status in ['pending', 'removed', 'rejected', 'cancelled']:
            Enrollment.objects.filter(pk=self.enrollment.pk).update(status=status)
            self.assertEqual(self.feed().status_code, 403)
        self.enrollment.save(update_fields=['status'])
        Course.objects.filter(pk=self.course.pk).update(release_at=timezone.now() + timedelta(days=1))
        self.assertEqual(self.feed().status_code, 403)
        Course.objects.filter(pk=self.course.pk).update(release_at=None)
        session = self.client.session
        session['guest_invitation'] = 'guest'
        session.save()
        self.assertEqual(self.feed().status_code, 403)
        self.assertFalse(DiscussionPost.objects.filter(course=self.course).exists())

    def test_topic_pages_and_reply_counts_do_not_fan_out(self):
        DiscussionPost.objects.bulk_create([
            DiscussionPost(course=self.course, author=self.member, subject='Topic', body=str(i)) for i in range(35)
        ])
        first = self.feed().data
        second = self.feed(before=first['next']).data
        self.assertEqual(len(first['items']), 30)
        self.assertEqual(len({row['id'] for row in first['items'] + second['items']}), 35)
        self.assertIsNone(second['next'])
        self.assertEqual(self.feed(before='x').status_code, 400)


INBOX = '/api/courses/inbox/'


class AnnouncementTests(CourseAudience):
    def publish(self, **changes):
        values = {'action': 'publish', 'request_id': str(uuid4()), 'subject': 'Briefing', 'body': 'Check the plan.', **changes}
        return self.client.post(self.url + 'announcements/', values, format='json')

    def mark(self, pk, read):
        return self.client.post(INBOX, {'id': pk, 'read': read}, format='json')

    def withdraw(self, pk):
        return self.client.post(self.url + 'announcements/', {'id': pk, 'action': 'withdraw'}, format='json')

    def test_snapshot_only_approved_students_and_idempotent_publication(self):
        self.assertEqual(self.publish().status_code, 403)
        self.switch(self.outsider)
        self.assertEqual(self.publish().status_code, 403)
        self.switch(self.owner)
        Enrollment.objects.filter(pk=self.second.pk).update(status='pending')
        key = str(uuid4())
        sent = self.publish(request_id=key)
        self.assertEqual(sent.status_code, 201, sent.data)
        self.assertEqual(sent.data, {'count': 1, 'queued': 0})
        self.assertEqual(self.publish(request_id=key).data, sent.data)
        self.assertEqual(self.publish(request_id=key, body='Changed').status_code, 409)
        self.assertEqual(CourseAnnouncement.objects.count(), 1)
        self.assertEqual(AnnouncementReceipt.objects.count(), 1)
        Enrollment.objects.filter(pk=self.second.pk).update(status='approved')
        self.switch(self.peer)
        self.assertEqual(self.client.get(INBOX).data['items'], [])
        self.assertEqual(self.client.get(self.url+'announcements/').data['items'], [])
        self.assertEqual(self.mark(CourseAnnouncement.objects.get().pk, True).status_code, 404)
        self.switch(self.member)
        self.assertEqual(self.client.get(INBOX).data['items'][0]['subject'], 'Briefing')
        self.assertEqual(self.client.get(self.url+'announcements/').data['items'][0]['body'], 'Check the plan.')

    def test_inbox_summary_counts_authorized_receipts_without_returning_messages(self):
        self.switch(self.owner)
        self.publish()
        notice = CourseAnnouncement.objects.get()
        self.switch(self.member)
        url = INBOX + '?summary=1'
        self.assertEqual(self.client.get(url).data, {'unread': 1, 'latest': notice.pk, 'total': 1})
        self.mark(notice.pk, True)
        self.assertEqual(self.client.get(url).data, {'unread': 0, 'latest': notice.pk, 'total': 1})
        self.switch(self.peer)
        self.assertEqual(self.client.get(url).data['unread'], 1)
        self.switch(self.member)
        Enrollment.objects.filter(pk=self.enrollment.pk).update(status='removed')
        self.assertEqual(self.client.get(url).data, {'unread': 0, 'latest': None, 'total': 0})

    def test_inbox_is_personal_read_state_and_live_scope_not_a_bearer_link(self):
        self.switch(self.owner)
        self.publish()
        notice = CourseAnnouncement.objects.get()
        self.switch(self.member)
        self.assertEqual(self.client.get(INBOX).data['unread'], 1)
        self.assertEqual(self.mark(notice.pk, True).status_code, 200)
        self.assertEqual(self.client.get(INBOX, {'unread': '1'}).data['items'], [])
        self.assertEqual(self.client.get(INBOX).data['unread'], 0)
        self.switch(self.peer)
        self.assertEqual(self.client.get(INBOX).data['unread'], 1)
        self.switch(self.member)
        self.mark(notice.pk, False)
        self.assertEqual(self.client.get(INBOX).data['unread'], 1)
        for status in ['removed', 'pending', 'rejected']:
            Enrollment.objects.filter(pk=self.enrollment.pk).update(status=status)
            self.assertEqual(self.client.get(INBOX).data['items'], [])
            self.assertEqual(self.mark(notice.pk, True).status_code, 404)
        self.enrollment.save(update_fields=['status'])
        self.assertEqual(self.withdraw(notice.pk).status_code, 403)
        self.switch(self.owner)
        self.assertEqual(self.withdraw(notice.pk).status_code, 200)
        self.assertTrue(self.client.get(self.url+'announcements/').data['items'][0]['hidden'])
        self.switch(self.member)
        self.assertEqual(self.client.get(INBOX).data['items'], [])
        self.assertEqual(self.mark(notice.pk, True).status_code, 404)

    def test_session_isolation_and_reassignment_and_course_cancellation(self):
        session, other = self.sessions()
        self.switch(self.owner)
        self.assertEqual(self.publish(session=session.pk).data['count'], 1)
        self.assertEqual(self.publish(subject='All').data['count'], 2)
        self.switch(self.peer)
        self.assertEqual([item['subject'] for item in self.client.get(INBOX).data['items']], ['All'])
        self.switch(self.member)
        self.assertEqual(self.client.get(INBOX).data['items'][1]['session'], session.title)
        self.enrollment.session = other
        self.enrollment.save(update_fields=['session'])
        self.assertEqual(self.client.get(INBOX).data['unread'], 1)
        other.cancelled = True
        other.save(update_fields=['cancelled'])
        self.assertEqual(self.client.get(INBOX).data['unread'], 0)
        self.switch(self.owner)
        self.assertEqual(self.publish(session=other.pk).status_code, 404)
        self.url = f'/api/courses/{self.other.pk}/'
        self.assertEqual(self.publish(session=session.pk).status_code, 403)
        self.switch(self.outsider)
        self.assertEqual(self.publish(session=session.pk).status_code, 404)

    def test_release_and_guest_and_input_guards(self):
        self.switch(self.owner)
        self.assertEqual(self.publish(request_id='bad').status_code, 400)
        self.assertEqual(self.publish(subject='\r\nInvalid\r\nheader').status_code, 400)
        self.assertEqual(self.publish(recipient=1).status_code, 400)
        self.assertEqual(self.publish(body=' ').status_code, 400)
        self.publish()
        Course.objects.filter(pk=self.course.pk).update(published=False)
        self.assertEqual(self.publish().status_code, 403)
        self.switch(self.member)
        self.assertEqual(self.client.get(INBOX).data['items'], [])
        session = self.client.session
        session['guest_invitation'] = 'guest'
        session.save()
        self.assertEqual(self.client.get(INBOX).status_code, 403)
        self.assertEqual(self.client.get(self.url+'announcements/').status_code, 403)

    @override_settings(**TEST_SETTINGS)
    def test_mail_uses_queue_once_per_eligible_recipient_with_plain_and_escaped_content(self):
        first, _ = self.sessions()
        self.switch(self.owner)
        key = str(uuid4())
        data = {'request_id': key, 'email': True, 'session': first.pk, 'body': '<img>\nPlease respond'}
        self.assertTrue(self.client.get(self.url + 'announcements/').data['can_email'])
        self.assertEqual(self.publish(**data).data, {'count': 1, 'queued': 1})
        self.assertEqual(self.publish(**data).data, {'count': 1, 'queued': 1})
        self.assertEqual(len(mail.outbox), 0)
        row = OutboundEmail.objects.get()
        self.assertEqual(row.recipient_user_id, self.member.pk)
        self.assertIn('<img>', row.body_text)
        self.assertNotIn('<img>', row.body_html)
        self.assertIn('&lt;img&gt;', row.body_html)
        self.assertIn('/my-training', row.body_text)
        self.assertFalse(deliver(claim_next(), mail.get_connection()))
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, [self.member.email])

    @override_settings(**TEST_SETTINGS)
    def test_revoked_scope_and_changed_address_and_withdrawal_cancel_before_delivery(self):
        first, other = self.sessions()
        self.switch(self.owner)
        self.publish(email=True, session=first.pk)
        Enrollment.objects.filter(pk=self.enrollment.pk).update(session=other)
        self.assertEqual(claim_next().status, 'cancelled')
        self.publish(email=True, session=other.pk)
        User.objects.filter(pk=self.member.pk).update(email='changed@example.test')
        self.assertEqual(claim_next().status, 'cancelled')
        claimed = claim_next()
        self.assertEqual(claimed.status, 'sending')
        self.withdraw(claimed.context['announcement_id'])
        self.assertFalse(deliver(claimed, mail.get_connection()))
        claimed.refresh_from_db()
        self.assertEqual(claimed.status, 'cancelled')
        self.assertIsNone(EmailQueueState.objects.get().active_email)
        self.assertEqual(EmailQueueState.objects.get().accepted_total, 0)
        self.assertEqual(len(mail.outbox), 0)

    @override_settings(**TEST_SETTINGS)
    def test_mail_authorization_and_disabling_are_checked_before_publication(self):
        self.switch(self.owner)
        with override_settings(EMAIL_NOTIFICATIONS_ENABLED=False):
            self.assertEqual(self.publish(email=True).status_code, 403)
            self.assertFalse(self.client.get(self.url + 'announcements/').data['can_email'])
        self.assertFalse(CourseAnnouncement.objects.exists())
        self.assertEqual(self.publish(email=True).data['queued'], 2)
        User.objects.filter(pk=self.owner.pk).update(role='learner')
        self.assertEqual(claim_next().status, 'cancelled')
        self.assertEqual(claim_next().status, 'cancelled')
        self.assertFalse(mail.outbox)

    def test_inbox_reads_only_publication_fields_without_media_or_credentials(self):
        self.switch(self.owner)
        for i in range(3):
            self.assertEqual(self.publish(subject=f'Notice {i}').status_code, 201)
        self.switch(self.member)
        with CaptureQueriesContext(connection) as queries:
            response = self.client.get(INBOX)
            self.assertEqual(len(response.data['items']), 3)
            self.assertEqual({item['author'] for item in response.data['items']}, {'Instructor'})
        reads = [row['sql'] for row in queries if 'training_announcementreceipt' in row['sql'].lower()]
        self.assertEqual(len(reads), 2)
        self.assertNotIn('"blocks"', ' '.join(reads))
        self.assertNotIn('"password"', ' '.join(reads))
        self.assertFalse(any('FROM "training_user"' in q['sql'] for q in queries))

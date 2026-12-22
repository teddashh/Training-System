
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from html import escape
from html.parser import HTMLParser
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.error import HTTPError

from django.conf import settings
from django.core import mail
from django.core.cache import cache
from django.core.exceptions import ImproperlyConfigured
from django.core.management import CommandError, call_command
from django.db import connection, connections, transaction
from django.test import TestCase, TransactionTestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from rest_framework.test import APIClient

from .brand import BRAND, TOKENS
from .course_sessions import cancel_registration, save_session
from .email_layout import FOOTER, description_excerpt, render_email
from .enrollments import enroll, review
from .mail import GraphMailError
from .models import (
    Course,
    CourseSession,
    EmailCode,
    EmailQueueState,
    Enrollment,
    Exam,
    LearningAssignment,
    OutboundEmail,
    User,
)
from .notifications import (
    UNKNOWN,
    claim_next,
    deliver,
    deliver_queued,
    enqueue,
    format_time,
    message_content,
    record_outcome,
    record_verification,
    sanitized_error,
)
from .runtime_settings import settings_snapshot, stored
from .tests import make_exam

TEST_SETTINGS = {"DEBUG": True, "EMAIL_BACKEND": "django.core.mail.backends.locmem.EmailBackend",
                     "EMAIL_NOTIFICATIONS_ENABLED": True, "EMAIL_QUEUE_BATCH": 20, "EMAIL_DAILY_LIMIT": 5000,
                     "NOTIFICATION_TIME_ZONE": "America/New_York", "DEFAULT_FROM_EMAIL": "itsupport@example.test"}


class ParsedEmail(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.elements = []
        self.text = []
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        self.elements.append((tag, dict(attrs)))

    def handle_data(self, data):
        self.text.append(data)


@override_settings(**TEST_SETTINGS, APP_ORIGIN="https://learn.example.test", APP_BASE_PATH="/training")
class NotificationContentTests(TestCase):
    def setUp(self):
        self.course = Course(pk=17, title="Team handoffs", description="Learn to share clear updates.",
                             category="Workplace skills", duration_minutes=45)
        self.exam = Exam(pk=23, title="Team assessment", duration_minutes=20, pass_score=80)
        self.actor = User(username="organizer", display_name="Alex Morgan")
        self.start = datetime(2026, 11, 20, 15, 30, tzinfo=UTC)
        self.session = CourseSession(title="Morning workshop", starts_at=self.start,
                                     ends_at=self.start + timedelta(hours=1), location="Room 2",
                                     meeting_url='https://meet.example.test/session?a=1&b="two"')

    def test_assignment_next_steps_and_buttons(self):
        for mode, approval, sentence, button in (
            ("scheduled", False, "Register for a training session.", "Select a session"),
            ("scheduled", True, "Register for a training session. Registration is subject to organizer approval.", "Select a session"),
            ("self_paced", False, "Training has been assigned to you. Open the course to begin.", "Open training"),
            ("self_paced", True, "Submit an enrollment request. Approval is required before you can access the training.", "Open training"),
        ):
            with self.subTest(mode=mode, approval=approval):
                self.course.delivery_mode, self.course.requires_approval = mode, approval
                _, text, html = message_content("New training assigned", self.course, actor=self.actor)
                self.assertIn("\n\n" + sentence + "\n\n", text)
                self.assertIn(escape(sentence), html)
                self.assertIn('>' + button + '</a>', html)
                self.assertIn("By: Alex Morgan", text)
                self.assertIn('>Assigned by</td>', html)
        _, text, html = message_content("New training assigned", self.exam)
        self.assertIn("An exam has been assigned to you. Review the exam details before you begin.", text)
        self.assertIn("An exam has been assigned to you. Review the exam details before you begin.", html)
        self.assertIn('>Open exam</a>', html)

    def test_event_next_steps_and_buttons(self):
        self.course.delivery_mode = "scheduled"
        for event, session, note, sentence, button in (
            # Session mails (registered, approved, cancelled, rescheduled) have their own short layout.
            ("Enrollment approved", None, "", "Your enrollment has been approved. Open the course to view availability.", "Open training"),
            ("Enrollment rejected", None, "Review details", "Your enrollment request was not approved. Review the organizer's note below.", "Open training"),
            ("Enrollment removed", self.session, "Review details", "Your enrollment has been cancelled. Review the organizer's note below.", "Open training"),
            ("Enrollment rejected", None, "", "Your enrollment request was not approved. Contact the organizer for further information.", "Open training"),
            ("Enrollment removed", None, "", "Your enrollment has been cancelled. Contact the organizer for further information.", "Open training"),
            ("Session cancelled", None, "", "This session has been cancelled. Check available sessions to register for an alternative.", "Select a session"),
        ):
            with self.subTest(event=event, session=bool(session), note=bool(note)):
                _, text, html = message_content(event, self.course, session=session, note=note)
                self.assertIn("\n\n" + sentence + "\n\n", text)
                self.assertIn(escape(sentence), html)
                self.assertIn('>' + button + '</a>', html)

    def test_training_area_name_in_fallback_notifications(self):
        self.course.delivery_mode = "scheduled"
        session = CourseSession()
        for event, selected_session, sentence in (
            ("You are registered", None,
             "Your registration is confirmed. View or update your registration in My Training."),
            ("Session registration confirmed", session,
             "Your registration is confirmed. Session details are available in My Training."),
            ("Enrollment approved", session,
             "Your registration is confirmed. Session details are available in My Training."),
        ):
            with self.subTest(event=event):
                _, text, html = message_content(event, self.course, session=selected_session)
                self.assertIn(sentence, text)
                self.assertIn(sentence, html)
                self.assertIn("/training/courses?course=17&action=register", text)

    def test_plain_text_facts_order_and_html_parity(self):
        _, text, html = message_content("Enrollment removed", self.course, actor=self.actor,
                                       due_at=self.start, session=self.session, approved=True,
                                       note="First line\n  Second line & details")
        lines = ["By: Alex Morgan", "Due: Fri, Nov 20, 2026, 10:30 AM (EST)", "Session: Morning workshop",
                 "Starts: Fri, Nov 20, 2026, 10:30 AM (EST)", "Ends: Fri, Nov 20, 2026, 11:30 AM (EST)",
                 "Location: Room 2", "Meeting link: " + self.session.meeting_url,
                 "Format: Self-paced", "Duration: About 45 min", "Category: Workplace skills",
                 "Note: First line\n  Second line & details",
                 "About this training: Learn to share clear updates.",
                 "Open training: https://learn.example.test/training/courses?course=17"]
        self.assertIn("Enrollment removed.\n\nTraining: Team handoffs", text)
        self.assertIn('>Reviewed by</td>', html)
        positions = [text.index("\n\n" + line) for line in lines]
        self.assertEqual(positions, sorted(positions))
        visible_html = " ".join(ParsedEmail(html).text)
        for line in lines:
            _label, value = line.split(": ", 1)
            self.assertIn(" ".join(value.split()), " ".join(visible_html.split()))
        self.assertTrue(text.endswith(FOOTER))
        self.assertIn(FOOTER, html)
        self.assertIn("First line<br>  Second line &amp; details", html)

    def test_actor_html_labels_preserve_plain_text_by_for_each_event(self):
        for event, label in (
            ("New training assigned", "Assigned by"),
            ("Enrollment approved", "Reviewed by"),
            ("Enrollment rejected", "Reviewed by"),
            ("Enrollment removed", "Reviewed by"),
            ("Session cancelled", "Updated by"),
            ("Session rescheduled", "Updated by"),
            ("Session registration confirmed", "By"),
            ("Other event", "By"),
        ):
            with self.subTest(event=event):
                _, text, html = message_content(event, self.course, actor=self.actor)
                self.assertIn("\n\nBy: Alex Morgan\n\n", text)
                self.assertIn('>' + label + '</td>', html)
                for html_label in ("Assigned by", "Reviewed by", "Updated by"):
                    self.assertNotIn(html_label + ":", text)

    def test_optional_facts_and_formats(self):
        self.course.duration_minutes = 0
        self.course.category = ""
        self.course.description = " \n\t "
        _, text, html = message_content("New training assigned", self.course)
        for label in ("By", "Due", "Session", "Starts", "Ends", "Location", "Meeting link",
                      "Duration", "Category", "Note", "About this training", "Time limit", "Questions", "Passing score"):
            self.assertNotIn(label + ":", text)
            self.assertNotIn('>' + label + '<', html)
        self.actor.display_name = ""
        self.session.title = self.session.location = self.session.meeting_url = ""
        self.session.starts_at = self.session.ends_at = None
        _, text, html = message_content("Enrollment approved", self.course, actor=self.actor,
                                       session=self.session, approved=True)
        self.assertIn("By: organizer", text)
        for label in ("Session", "Starts", "Ends", "Location", "Meeting link"):
            self.assertNotIn(label + ":", text)
            self.assertNotIn('>' + label + '<', html)
        for venue, expected in (("online", "Scheduled online sessions"), ("onsite", "On-site sessions")):
            self.course.delivery_mode, self.course.venue = "scheduled", venue
            _, text, html = message_content("New training assigned", self.course)
            self.assertIn("Format: " + expected, text)
            self.assertIn(expected, html)

    def test_exam_facts_do_not_query_related_questions(self):
        for count in (None, 10):
            self.exam.questions_per_attempt = count
            with settings_snapshot(stored()), self.assertNumQueries(0):
                _, text, html = message_content("New training assigned", self.exam)
            for fact in ("Time limit: 20 min", "Passing score: 80%"):
                self.assertIn(fact, text)
                self.assertIn(fact.split(": ")[1], html)
            self.assertIn('>Passing score</td>', html)
            self.assertIn('>80%</td>', html)
            self.assertNotIn('Pass mark', text + html)
            self.assertEqual("Questions: 10" in text, count is not None)
            self.assertEqual('>Questions<' in html, count is not None)
            for label in ("Format", "Duration", "Category"):
                self.assertNotIn(label + ":", text)
                self.assertNotIn('>' + label + '<', html)
        self.exam.duration_minutes = 0
        self.exam.pass_score = 0
        _, text, _ = message_content("New training assigned", self.exam)
        self.assertNotIn("Time limit:", text)
        self.assertIn("Passing score: 0", text)

    def test_meeting_link_requires_approved_and_nonempty_url(self):
        for approved in (False, True):
            for meeting_url in ("", "https://meet.example.test/room?a=1&b=2"):
                with self.subTest(approved=approved, meeting_url=meeting_url):
                    self.session.meeting_url = meeting_url
                    _, text, html = message_content("Session rescheduled", self.course,
                                                   session=self.session, approved=approved)
                    self.assertEqual("Meeting link:" in text, bool(approved and meeting_url))
                    links = [attrs['href'] for tag, attrs in ParsedEmail(html).elements if tag == 'a']
                    self.assertEqual(meeting_url in links, bool(approved and meeting_url))

    def test_description_is_plain_collapsed_and_cut_at_word_boundary(self):
        self.assertEqual(description_excerpt("  Clear\n\t useful\u3000updates.  "), "Clear useful updates.")
        for short in ("Short description.", "a < b and c > d", "<p>Clear &amp; useful updates.</p>"):
            self.assertEqual(description_excerpt(short), short)
        self.assertEqual(description_excerpt("x" * 280), "x" * 280)
        for description, expected in (("word " * 100, " ".join(["word"] * 56) + "…"),
                                      ("學習" * 300, "學習" * 140 + "…"),
                                      ("x" * 281, "x" * 280 + "…")):
            self.course.description = description
            excerpt = description_excerpt(description)
            self.assertEqual(excerpt, expected)
            _, text, html = message_content("New training assigned", self.course)
            self.assertIn("About this training: " + excerpt, text)
            self.assertIn(escape(excerpt), html)

    def test_description_backoff_threshold_and_trailing_punctuation(self):
        # An early space must not discard most of a long unbroken description.
        self.assertEqual(description_excerpt("a" * 200 + " " + "b" * 400),
                         "a" * 200 + " " + "b" * 79 + "…")
        self.assertEqual(description_excerpt("a" * 201 + " " + "b" * 400), "a" * 201 + "…")
        for punctuation in ("。，", ",;", "!?", "—:"):
            self.assertEqual(description_excerpt("學" * 278 + punctuation + "習" * 320), "學" * 278 + "…")
        self.assertEqual(description_excerpt("Short text,;"), "Short text,;")

    def test_description_caption_matches_target_and_preserves_plain_text(self):
        description = 'a < b and c > d; <script> &amp; "quoted"'
        for target, caption in ((self.course, "About this training"), (self.exam, "About this exam")):
            with self.subTest(target=target._meta.model_name):
                target.description = description
                _, text, html = message_content("New training assigned", target)
                self.assertIn(caption + ": " + description, text)
                self.assertIn('>' + caption + '</p>', html)
                self.assertIn(escape(description), html)
                self.assertNotIn('<script>', html)
                other_caption = "About this exam" if target == self.course else "About this training"
                self.assertNotIn(other_caption, text + html)
                target.description = " \n\t "
                _, text, html = message_content("New training assigned", target)
                self.assertNotIn(caption, text + html)

    def test_outlook_button_note_cell_and_mobile_gutter(self):
        _, _, html = message_content("New training assigned", self.course, note="First\nSecond")
        elements = ParsedEmail(html).elements
        button = next(attrs for tag, attrs in elements if tag == 'a')
        for side, size in (("top", 12), ("bottom", 12), ("left", 22), ("right", 22)):
            self.assertIn(f"border-{side}:{size}px solid {TOKENS['brand-blue']}", button['style'])
        self.assertNotIn('padding', button['style'])
        note_cells = [attrs for tag, attrs in elements if tag == 'td'
                      and f"border-left:4px solid {TOKENS['brand-blue']}" in attrs.get('style', '')]
        self.assertEqual(len(note_cells), 1)
        self.assertIn('padding:16px', note_cells[0]['style'])
        self.assertIn('background-color:#fafafa', note_cells[0]['style'])
        self.assertIn('First<br>Second', html)
        outer_cell = next(attrs for tag, attrs in elements if tag == 'td')
        self.assertEqual(outer_cell['style'], 'padding:16px 8px')

    def test_escaping_safe_markup_and_only_expected_links(self):
        dangerous = '<script>alert("x")</script> & \'quoted\''
        self.course.title = self.session.title = self.session.location = dangerous
        self.actor.display_name = dangerous
        self.course.category = dangerous
        note = dangerous + "\nNext line"
        _, text, html = message_content("Enrollment removed", self.course, actor=self.actor,
                                       session=self.session, note=note, approved=True)
        self.assertIn("Training: " + dangerous, text)
        self.assertIn("Note: " + note, text)
        self.assertGreaterEqual(html.count(escape(dangerous)), 6)
        parsed = ParsedEmail(html)
        self.assertEqual([a['href'] for tag, a in parsed.elements if tag == 'a'],
                         [self.session.meeting_url, "https://learn.example.test/training/courses?course=17"])
        for forbidden in ('<img', '<style', '<script', 'class=', '<form', 'position:', 'display:flex', 'display:grid'):
            self.assertNotIn(forbidden, html.lower())
        for tag, attrs in parsed.elements:
            self.assertFalse(any(name.startswith('on') for name in attrs))
            if tag == 'table':
                self.assertEqual({key: attrs[key] for key in ('role', 'cellpadding', 'cellspacing', 'border')},
                                 {"role": 'presentation', "cellpadding": '0', "cellspacing": '0', "border": '0'})
        self.assertIn('width="600"', html)
        self.assertIn('width:100%;max-width:600px', html)
        self.assertIn('word-break:break-word', html)

    def test_numeric_routes_unchanged_with_and_without_mount(self):
        for base in ("", "/training"):
            with override_settings(APP_BASE_PATH=base):
                for target, mode, route in (
                    (self.course, 'self_paced', '/courses?course=17'),
                    (self.course, 'scheduled', '/courses?course=17&action=register'),
                    (self.exam, None, '/exams?exam=23'),
                ):
                    if mode:
                        target.delivery_mode = mode
                    _, text, html = message_content("New training assigned", target)
                    url = "https://learn.example.test" + base + route
                    self.assertIn("Open training: " + url + "\n\n", text)
                    self.assertEqual([a['href'] for tag, a in ParsedEmail(html).elements if tag == 'a'], [url])
                    self.assertNotIn('redirect', html)
                    self.assertNotIn('#', url)

    def test_samples_are_offline_and_cover_all_events(self):
        with TemporaryDirectory() as directory, self.assertNumQueries(0), patch('training.notifications.send_message') as send:
            call_command('render_notification_samples', directory, stdout=StringIO())
            files = list(Path(directory).glob('*.html'))
            self.assertEqual(len(files), 22)
            for file in files:
                self.assertIn(BRAND['title'], file.read_text())
                self.assertTrue(file.with_suffix('.txt').exists())
            subjects = '\n'.join(file.read_text().splitlines()[0] for file in Path(directory).glob('*.txt'))
            for event in ('New training assigned', 'Enrollment rejected', 'Enrollment removed', 'Registration confirmed: ',
                          'Registration approved: ', 'Registration pending approval: ', 'Session updated: ', 'Registration cancelled: ', 'Session reminder: ', 'Exam available: ',
                          'Exam reminder: '):
                self.assertIn(event, subjects)
            send.assert_not_called()
        with override_settings(DEBUG=False), self.assertRaises(CommandError):
            call_command('render_notification_samples', '/unused', stdout=StringIO())


@override_settings(**TEST_SETTINGS)
class NotificationEventsTests(TestCase):
    def setUp(self):
        # Database users reset between tests; their process-local throttle keys must too.
        cache.clear()
        self.addCleanup(cache.clear)
        self.admin = User.objects.create_user("notice-admin", email="admin@example.test", role="admin", display_name="A <Manager>")
        self.user = User.objects.create_user("notice-learner", email="learner@example.test")
        self.course = Course.objects.create(title='Safety <script>alert("x")</script>', owner=self.admin, published=True)
        self.client = APIClient()
        self.client.force_authenticate(self.admin)
        self.start = timezone.now() + timedelta(days=2)

    def assign(self, **values):
        return self.client.post("/api/assignments/", {
            "kind": "course", "target_id": self.course.pk, "audience": "people",
            "people": [self.user.pk], "notes": '<img src=x onerror="bad()">',
            **values,
        }, format="json")

    def session(self):
        self.course.delivery_mode = "scheduled"
        self.course.save()
        return CourseSession.objects.create(course=self.course, title="Morning group",
            starts_at=self.start, ends_at=self.start + timedelta(hours=1), capacity=20)

    def test_assignment_receipt_dedupe_and_html_escaping(self):
        due = datetime(2026, 11, 11, 19, 30, tzinfo=UTC)
        result = self.assign(due_at=due.isoformat())
        self.assertEqual(result.status_code, 201)
        self.assertEqual((result.data['emails_queued'], result.data['people_without_email']), (1, 0))
        row = OutboundEmail.objects.get()
        self.assertIn('New training assigned', row.subject)
        self.assertIn('Wed, Nov 11, 2026, 2:30 PM (EST)', row.body_text)
        self.assertIn('A <Manager>', row.body_text)
        self.assertIn('&lt;script&gt;', row.body_html)
        self.assertNotIn('<script>', row.body_html)
        self.assertNotIn('<img', row.body_html)
        self.assertIn('Note:', row.body_text)
        assignment = LearningAssignment.objects.get()
        expected = message_content('New training assigned', self.course, actor=self.admin,
                                   due_at=assignment.due_at, note=assignment.notes)
        self.assertEqual((row.subject, row.body_text, row.body_html), expected)
        self.assertEqual(row.context, {'assignment_id': LearningAssignment.objects.get().pk, 'course_id': self.course.pk})
        self.assertEqual(self.assign().data['emails_queued'], 0)
        self.assertEqual(OutboundEmail.objects.count(), 1)

    def test_enqueue_dedupe_key(self):
        args = {"kind": 'assignment', "user": self.user, "target": self.course, "event": 'Assigned', "dedupe_key": 'one-event'}
        with transaction.atomic():
            self.assertTrue(enqueue(**args))
            self.assertFalse(enqueue(**args))
        self.assertEqual(OutboundEmail.objects.count(), 1)

    def test_notify_false(self):
        self.assertEqual(self.assign(notify=False).data['emails_queued'], 0)
        self.assertEqual(LearningAssignment.objects.count(), 1)
        self.assertFalse(OutboundEmail.objects.exists())

    def test_missing_email_reported(self):
        self.user.email = ''
        self.user.save()
        response = self.assign()
        self.assertEqual(response.data['people_without_email'], 1)
        self.assertEqual(response.data['emails_queued'], 0)

    def test_inactive_skipped(self):
        self.user.is_active = False
        self.user.save()
        self.assertEqual(self.assign().status_code, 400)
        self.assertFalse(enqueue(kind='assignment', user=self.user, target=self.course, event='Assigned', dedupe_key='inactive'))
        self.assertFalse(OutboundEmail.objects.exists())

    @override_settings(EMAIL_NOTIFICATIONS_ENABLED=False)
    def test_disabled_never_enqueues(self):
        self.assertEqual(self.assign().data['emails_queued'], 0)
        session = self.session()
        enroll(self.user, self.course.pk, {'session': session.pk})
        self.assertFalse(OutboundEmail.objects.exists())

    def test_enqueue_failure_rolls_back_assignment(self):
        with (
            patch('training.notifications.enqueue', side_effect=RuntimeError('local test')),
            self.assertRaises(RuntimeError),
        ):
            self.assign()
        self.assertFalse(LearningAssignment.objects.exists())

    def test_self_paced_stays_quiet_and_pending_gets_receipt(self):
        enroll(self.user, self.course.pk, {})
        self.assertFalse(OutboundEmail.objects.exists())
        other = User.objects.create_user('pending-learner', email='pending@example.test')
        self.course.requires_approval = True
        self.course.save()
        session = self.session()
        row = enroll(other, self.course.pk, {'session': session.pk})
        self.assertEqual(row.status, 'pending')
        self.assertEqual(OutboundEmail.objects.get().kind, 'request_received')

    def test_immediate_scheduled_registration_and_learner_cancellation(self):
        session = self.session()
        row = enroll(self.user, self.course.pk, {'session': session.pk})
        message = OutboundEmail.objects.get()
        # One session only: no session name, just When and Where.
        self.assertNotIn('Morning group', message.body_text)
        self.assertIn('Date and time:', message.body_text)
        self.assertIn('Location:', message.body_text)
        self.assertTrue(message.subject.startswith('Registration confirmed: '))
        enroll(self.user, self.course.pk, {'session': session.pk})
        self.assertEqual(OutboundEmail.objects.count(), 1)
        cancel_registration(self.user, self.course.pk, {'revision': row.revision})
        self.assertEqual(OutboundEmail.objects.count(), 2)
        self.assertEqual(OutboundEmail.objects.latest('pk').kind, 'registration_cancelled')

    def test_review_decisions_and_idempotence(self):
        for decision, before in [('approved', 'pending'), ('rejected', 'pending'),
                                 ('removed', 'approved')]:
            with self.subTest(decision=decision, before=before):
                Enrollment.objects.all().delete()
                OutboundEmail.objects.all().delete()
                row = Enrollment.objects.create(user=self.user, course=self.course, status=before)
                data = {'decision': decision, 'revision': 0, 'note': 'Please contact your supervisor.'}
                review(self.admin, self.course.pk, row.pk, data)
                review(self.admin, self.course.pk, row.pk, data)
                message = OutboundEmail.objects.get()
                self.assertEqual(message.kind, 'enrollment_' + decision)
                self.assertIn(data['note'], message.body_text)
                self.assertIn(self.admin.display_name, message.body_text)

    def test_original_roster_rules(self):
        session = self.session()
        row = Enrollment.objects.create(user=self.user, course=self.course, session=session, status='pending')
        url = f'/api/courses/{self.course.pk}/enrollments/{row.pk}/review/'
        for decision in ('cancelled', 'removed'):
            self.assertEqual(self.client.post(url, {'decision': decision, 'revision': 0, 'note': 'Review'}, format='json').status_code, 400)
        row.refresh_from_db()
        self.assertEqual(row.status, 'pending')
        self.assertFalse(OutboundEmail.objects.exists())

    def test_review_notes_only_and_confirmation_has_no_note(self):
        session = self.session()
        row = enroll(self.user, self.course.pk, {'session': session.pk, 'note': 'Learner private request'})
        self.assertNotIn('Learner private request', OutboundEmail.objects.get().body_text)
        row.status = 'pending'; row.save()
        review(self.admin, self.course.pk, row.pk, {'decision': 'approved', 'revision': row.revision, 'note': ''})
        self.assertNotIn('Learner private request', OutboundEmail.objects.latest('id').body_text)
        row.refresh_from_db()
        review(self.admin, self.course.pk, row.pk, {'decision': 'removed', 'revision': row.revision, 'note': 'Reviewer instruction'})
        message = OutboundEmail.objects.latest('id')
        self.assertIn('Reviewer instruction', message.body_text)
        self.assertNotIn('Learner private request', message.body_text)

    def test_reassignment_notifies_once_per_reactivation(self):
        self.assertEqual(self.assign().data['emails_queued'], 1)
        assignment = LearningAssignment.objects.get()
        for _ in range(2):
            self.assertEqual(self.client.post(f'/api/assignments/{assignment.pk}/cancel/', {}, format='json').status_code, 200)
            self.assertEqual(self.assign().data['emails_queued'], 1)
            self.assertEqual(self.assign().data['emails_queued'], 0)
        self.assertEqual(OutboundEmail.objects.count(), 3)
        self.assertEqual(len(set(OutboundEmail.objects.values_list('dedupe_key', flat=True))), 3)

    def test_enqueued_expiry_seven_days_or_session_end(self):
        now = timezone.now()
        with patch('training.notifications.timezone.now', return_value=now):
            self.assign()
        self.assertEqual(OutboundEmail.objects.get().expires_at, now + timedelta(days=7))
        session = self.session()
        enroll(self.user, self.course.pk, {'session': session.pk})
        self.assertEqual(OutboundEmail.objects.latest('id').expires_at, session.ends_at)
        session.ends_at = now + timedelta(days=10)
        with patch('training.notifications.timezone.now', return_value=now):
            enqueue(kind='session_rescheduled', user=self.user, target=self.course, event='Rescheduled', session=session, dedupe_key='long-session')
        self.assertEqual(OutboundEmail.objects.latest('id').expires_at, now + timedelta(days=7))

    def test_reschedule_and_cancel_only_current_registrants(self):
        session = self.session()
        for index, status in enumerate(('approved', 'pending', 'rejected', 'removed', 'cancelled')):
            user = User.objects.create_user(f'registrant-{index}', email=f'registrant-{index}@example.test')
            Enrollment.objects.create(course=self.course, user=user, session=session, status=status)
        inactive = User.objects.create_user('inactive-registrant', email='inactive@example.test', is_active=False)
        Enrollment.objects.create(course=self.course, user=inactive, session=session, status='approved')
        save_session(self.admin, self.course.pk, {'starts_at': self.start + timedelta(hours=2),
            'ends_at': self.start + timedelta(hours=3), 'revision': 0}, session.pk)
        self.assertEqual(OutboundEmail.objects.filter(kind='session_rescheduled').count(), 2)
        save_session(self.admin, self.course.pk, {'cancelled': True, 'revision': 1}, session.pk)
        self.assertEqual(OutboundEmail.objects.filter(kind='session_cancelled').count(), 2)
        save_session(self.admin, self.course.pk, {'cancelled': True, 'revision': 2}, session.pk)
        self.assertEqual(OutboundEmail.objects.count(), 4)

    def test_session_title_or_capacity_change_does_not_notify(self):
        session = self.session()
        Enrollment.objects.create(course=self.course, user=self.user, session=session)
        save_session(self.admin, self.course.pk, {'title': 'Renamed', 'capacity': 30, 'revision': 0}, session.pk)
        self.assertFalse(OutboundEmail.objects.exists())

    def test_review_and_session_notifications_roll_back_with_event(self):
        session = self.session()
        row = Enrollment.objects.create(course=self.course, user=self.user, session=session, status='pending')
        with patch('training.notifications.enqueue', side_effect=RuntimeError('local failure')):
            with self.assertRaises(RuntimeError):
                review(self.admin, self.course.pk, row.pk, {'decision': 'approved', 'revision': 0, 'note': ''})
            with self.assertRaises(RuntimeError):
                save_session(self.admin, self.course.pk, {'cancelled': True, 'revision': 0}, session.pk)
        row.refresh_from_db(); session.refresh_from_db()
        self.assertEqual((row.status, row.revision), ('pending', 0))
        self.assertFalse(session.cancelled)
        self.assertEqual(session.revision, 0)
        self.assertFalse(OutboundEmail.objects.exists())

    def test_end_time_change_notifies(self):
        session = self.session()
        Enrollment.objects.create(course=self.course, user=self.user, session=session)
        save_session(self.admin, self.course.pk, {'ends_at': self.start + timedelta(hours=2), 'revision': 0}, session.pk)
        self.assertEqual(OutboundEmail.objects.get().kind, 'session_rescheduled')

    def test_publication_results_invitation_and_scheduler_do_not_enqueue(self):
        from django.core.management import call_command

        from .services import finalize, identity_for_user, start_attempt
        result = self.client.patch(f'/api/courses/{self.course.pk}/', {'published': False}, format='json')
        self.assertEqual(result.status_code, 200)
        exam = make_exam(self.admin)
        self.assertEqual(self.client.patch(f'/api/exams/{exam.pk}/', {'published': True}, format='json').status_code, 200)
        finalize(start_attempt(exam.pk, identity_for_user(self.user)))
        response = self.client.post('/api/invitations/issue/', {'exam': exam.pk, 'key': self.user.email}, format='json')
        self.assertEqual(response.status_code, 201)
        call_command('expire_attempts', verbosity=0)
        self.assertFalse(OutboundEmail.objects.exists())

    @override_settings(APP_ORIGIN='https://training.example.test', APP_BASE_PATH='/training')
    def test_course_and_exam_numeric_links(self):
        self.assign()
        self.assertIn(f'https://training.example.test/training/courses?course={self.course.pk}', OutboundEmail.objects.get().body_text)
        exam = make_exam(self.admin)
        self.assign(kind='exam', target_id=exam.pk)
        self.assertIn(f'https://training.example.test/training/exams?exam={exam.pk}', OutboundEmail.objects.latest('id').body_text)
        self.assertNotIn('redirect', OutboundEmail.objects.latest('id').body_text)

    def test_timezone_dst(self):
        value = format_time(datetime(2026, 7, 1, 18, 30, tzinfo=UTC))
        self.assertEqual('Wed, Jul 1, 2026, 2:30 PM (EDT)', value)


@override_settings(**TEST_SETTINGS)
class EmailWorkerTests(TestCase):
    def setUp(self):
        # Database users reset between tests; their process-local throttle keys must too.
        cache.clear()
        self.addCleanup(cache.clear)
        self.pause = patch('training.notifications.sleep').start()
        self.addCleanup(patch.stopall)
        self.user = User.objects.create_user('queue-user', email='learner@example.test')

    def queued(self, **extra):
        values = {"kind": 'assignment', "recipient_user": self.user, "to_email": self.user.email,
                      "subject": 'Training', "body_text": 'Learn', "body_html": '<p>Learn</p>',
                      "expires_at": timezone.now() + timedelta(days=7)}
        return OutboundEmail.objects.create(**(values | extra))

    def resume(self):
        EmailQueueState.objects.filter(pk=1).update(paused_until=timezone.now() - timedelta(seconds=1))

    @override_settings(EMAIL_DAILY_LIMIT=1)
    def test_daily_limit_holds_without_failure_and_still_expires(self):
        record_verification('sign_in_code', self.user.email, user=self.user)
        state = EmailQueueState.objects.get()
        state.consecutive_failures = 3
        state.last_error = 'delivery result unknown'
        state.save()
        pending = self.queued()
        expired = self.queued(expires_at=timezone.now() - timedelta(seconds=1))
        with patch('training.notifications.send_message') as send:
            self.assertEqual(deliver_queued(), 0)
            send.assert_not_called()
        pending.refresh_from_db()
        expired.refresh_from_db()
        state.refresh_from_db()
        self.assertEqual((pending.status, pending.attempts, pending.last_error), ('queued', 0, ''))
        self.assertEqual((expired.status, expired.attempts, expired.last_error),
                         ('cancelled', 0, 'Expired before delivery.'))
        self.assertEqual((state.consecutive_failures, state.last_error, state.paused_until),
                         (3, 'delivery result unknown', None))

    @override_settings(EMAIL_DAILY_LIMIT=1)
    def test_daily_limit_resumes_at_rolling_boundary(self):
        now = timezone.now()
        record_verification('guest_verification', 'guest@example.test')
        OutboundEmail.objects.filter(status='sent').update(sent_at=now - timedelta(hours=24) + timedelta(seconds=1))
        row = self.queued()
        with patch('training.notifications.timezone.now', return_value=now):
            self.assertEqual(deliver_queued(), 0)
        with patch('training.notifications.timezone.now', return_value=now + timedelta(seconds=1)):
            self.assertEqual(deliver_queued(), 1)
        row.refresh_from_db()
        self.assertEqual((row.status, row.attempts), ('sent', 1))

    @override_settings(EMAIL_DAILY_LIMIT=2)
    def test_daily_limit_counts_once_per_batch_and_stops_at_limit(self):
        for _ in range(4):
            self.queued()
        with CaptureQueriesContext(connection) as queries:
            self.assertEqual(deliver_queued(), 2)
        counts = [q['sql'] for q in queries if 'COUNT(' in q['sql'].upper() and 'training_outboundemail' in q['sql']]
        self.assertEqual(len(counts), 1)
        self.assertEqual(OutboundEmail.objects.filter(status='queued', attempts=0).count(), 2)

    @override_settings(EMAIL_DAILY_LIMIT=2)
    def test_daily_limit_accounts_for_acceptance_during_batch(self):
        self.queued()
        waiting = self.queued()
        # A synchronous send can finish between the batch count and the next claim.
        with patch('training.notifications.send_message', side_effect=lambda row, transport:
                   record_verification('guest_verification', 'guest@example.test')) as send:
            self.assertEqual(deliver_queued(), 1)
            self.assertEqual(send.call_count, 1)
        waiting.refresh_from_db()
        self.assertEqual((waiting.status, waiting.attempts), ('queued', 0))

    @override_settings(EMAIL_DAILY_LIMIT=0)
    def test_zero_daily_limit_disables_count_and_hold(self):
        record_verification('sign_in_code', self.user.email, user=self.user)
        self.queued()
        with patch('training.notifications.accepted_last_day') as count:
            self.assertEqual(deliver_queued(), 1)
            count.assert_not_called()

    def test_success_claimed_before_send(self):
        row = self.queued()
        def inspect(message, **kwargs):
            current = OutboundEmail.objects.get(pk=row.pk)
            self.assertEqual((current.status, current.attempts), ('sending', 1))
            self.assertEqual(EmailQueueState.objects.get().active_email_id, row.pk)
            self.assertEqual(message.from_email, settings.DEFAULT_FROM_EMAIL)
            self.assertEqual(message.alternatives[0].mimetype, 'text/html')
            return 1
        with patch('django.core.mail.EmailMultiAlternatives.send', autospec=True, side_effect=inspect):
            self.assertEqual(deliver_queued(), 1)
        row.refresh_from_db()
        self.assertEqual(row.status, 'sent')
        self.assertIsNotNone(row.sent_at)
        self.assertIsNone(EmailQueueState.objects.get().active_email_id)
        self.assertEqual(deliver_queued(), 0)

    def test_locmem_delivery(self):
        self.queued()
        deliver_queued()
        self.assertEqual(len(mail.outbox), 1)

    @override_settings(EMAIL_BACKEND='training.mail.ConfiguredEmailBackend', EMAIL_SERVER=True,
                       EMAIL_TRANSPORT_BACKEND='training.mail.GraphEmailBackend',
                       EMAIL_ALLOWED_DOMAINS=['example.test'],
                       GRAPH_MAIL_TENANT_ID='11111111-1111-1111-1111-111111111111',
                       GRAPH_MAIL_CLIENT_ID='22222222-2222-2222-2222-222222222222',
                       GRAPH_MAIL_CLIENT_SECRET='synthetic-secret', GRAPH_MAIL_SENDER=TEST_SETTINGS['DEFAULT_FROM_EMAIL'])
    def test_graph_queue_reuses_token_only_within_delivery_pass(self):
        rows = [self.queued() for _ in range(3)]
        with patch('training.mail.msal.ConfidentialClientApplication') as client, patch('training.mail.build_opener') as opener:
            client.return_value.acquire_token_for_client.return_value = {'access_token': 'synthetic-token'}
            opener.return_value.open.return_value.__enter__.return_value.status = 202
            self.assertEqual(deliver_queued(), 3)
            self.assertEqual(client.return_value.acquire_token_for_client.call_count, 1)
            self.assertEqual(opener.return_value.open.call_count, 3)
            for row in rows:
                row.refresh_from_db()
                self.assertEqual((row.status, row.attempts, row.last_error), ('sent', 1, ''))
                self.assertIsNotNone(row.sent_at)
            self.queued()
            self.assertEqual(deliver_queued(), 1)
            self.assertEqual(client.return_value.acquire_token_for_client.call_count, 2)
        state = EmailQueueState.objects.get()
        self.assertEqual(state.accepted_total, 4)
        self.assertIsNone(state.active_email_id)

    @override_settings(EMAIL_BACKEND='training.mail.ConfiguredEmailBackend', EMAIL_SERVER=True,
                       EMAIL_TRANSPORT_BACKEND='training.mail.GraphEmailBackend',
                       EMAIL_ALLOWED_DOMAINS=['example.test'],
                       GRAPH_MAIL_TENANT_ID='11111111-1111-1111-1111-111111111111',
                       GRAPH_MAIL_CLIENT_ID='22222222-2222-2222-2222-222222222222',
                       GRAPH_MAIL_CLIENT_SECRET='synthetic-secret', GRAPH_MAIL_SENDER=TEST_SETTINGS['DEFAULT_FROM_EMAIL'])
    def test_graph_queue_preserves_mixed_outcomes_and_stops_on_failure(self):
        sent = self.queued()
        refused = self.queued(to_email='learner@outside.test')
        failed, waiting = self.queued(), self.queued()
        with patch('training.mail.msal.ConfidentialClientApplication') as client, patch('training.mail.build_opener') as opener:
            client.return_value.acquire_token_for_client.return_value = {'access_token': 'synthetic-token'}
            accepted = opener.return_value.open.return_value
            accepted.__enter__.return_value.status = 202
            opener.return_value.open.side_effect = [accepted, HTTPError('https://graph.microsoft.com', 400, '', {}, None)]
            self.assertEqual(deliver_queued(), 2)
            self.assertEqual(client.return_value.acquire_token_for_client.call_count, 1)
            self.assertEqual(opener.return_value.open.call_count, 2)
        for row in (sent, refused, failed, waiting):
            row.refresh_from_db()
        self.assertEqual([(row.status, row.attempts) for row in (sent, refused, failed, waiting)],
                         [('sent', 1), ('cancelled', 0), ('failed', 1), ('queued', 0)])
        self.assertEqual(refused.last_error, 'Recipient is outside the allowed domains.')
        self.assertEqual(failed.last_error, f'{UNKNOWN} (HTTP 400).')
        self.assertIsNotNone(sent.sent_at)
        self.assertTrue(all(row.sent_at is None for row in (refused, failed, waiting)))
        state = EmailQueueState.objects.get()
        self.assertEqual((state.accepted_total, state.consecutive_failures), (1, 1))
        self.assertIsNone(state.active_email_id)
        self.assertGreater(state.paused_until, timezone.now())

    def test_429_pauses_whole_queue_including_new_rows_without_failure(self):
        first, second = self.queued(), self.queued()
        with patch('training.notifications.send_message', side_effect=GraphMailError('ignored', status_code=429)) as send:
            self.assertEqual(deliver_queued(), 1)
            later = self.queued()
            self.assertEqual(deliver_queued(), 0)
            self.assertIsNone(claim_next())
            self.assertEqual(send.call_count, 1)
        for row in (first, second, later):
            row.refresh_from_db()
            self.assertEqual(row.status, 'queued')
        self.assertEqual([first.attempts, second.attempts, later.attempts], [1, 0, 0])
        self.assertIn('HTTP 429', first.last_error)
        self.resume()
        self.assertEqual(deliver_queued(), 3)
        self.assertEqual(EmailQueueState.objects.get().consecutive_failures, 0)

    def test_retry_after_honoured_and_clamped(self):
        now = timezone.now()
        for status in (429, 503):
            for header, seconds in ((1, 60), (300, 300), (86400, 3600)):
                record_outcome()
                self.queued(next_attempt_at=now)
                with (
                    patch('training.notifications.timezone.now', return_value=now),
                    patch('training.notifications.send_message', side_effect=GraphMailError('ignored', status_code=status, retry_after=header)),
                ):
                    deliver_queued()
                self.assertEqual(EmailQueueState.objects.get().paused_until, now + timedelta(seconds=seconds))
                self.assertFalse(OutboundEmail.objects.filter(status='failed').exists())
                OutboundEmail.objects.all().delete()

    def test_mailbox_errors_pause_and_never_fail_or_cap_attempts(self):
        for error in [GraphMailError('ignored', status_code=code) for code in (401, 403, 404, 503)] + [
            GraphMailError('Graph mail authentication failed.'),
            GraphMailError('Message sender differs from the configured Graph mailbox.'),
            ImproperlyConfigured('secret text'),
        ]:
            record_outcome()
            row = self.queued(attempts=50)
            with patch('training.notifications.send_message', side_effect=error) as send:
                deliver_queued(); deliver_queued()
                self.assertEqual(send.call_count, 1)
            row.refresh_from_db()
            self.assertEqual((row.status, row.attempts), ('queued', 51))
            self.assertTrue(row.last_error)
            self.assertNotIn('secret', row.last_error)
            OutboundEmail.objects.all().delete()

    def test_consecutive_failures_backoff_and_accepted_message_resets(self):
        row = self.queued()
        with patch('training.notifications.send_message', side_effect=GraphMailError('ignored', status_code=429)):
            for minutes in (1, 2, 4, 8, 15, 15):
                self.resume()
                now = timezone.now()
                with patch('training.notifications.timezone.now', return_value=now):
                    deliver_queued()
                self.assertEqual(EmailQueueState.objects.get().paused_until, now + timedelta(minutes=minutes))
        self.resume()
        deliver_queued()
        row.refresh_from_db()
        self.assertEqual((row.status, row.attempts), ('sent', 7))
        self.assertEqual(EmailQueueState.objects.get().consecutive_failures, 0)
        self.assertIsNone(EmailQueueState.objects.get().paused_until)
        record_outcome(TimeoutError())
        self.assertEqual(EmailQueueState.objects.get().consecutive_failures, 1)

    def test_unknown_outcomes_fail_once_stop_batch_and_log_only_metadata(self):
        errors = [GraphMailError('ignored', status_code=code) for code in (400, 422, 500, 502, 504)]
        errors += [TimeoutError('secret code 123456'), OSError('secret'), RuntimeError('secret')]
        for error in errors:
            record_outcome()
            first, second = self.queued(), self.queued()
            with patch('training.notifications.send_message', side_effect=error) as send:
                with self.assertLogs('training.notifications', level='WARNING') as logs:
                    deliver_queued()
                self.assertEqual(send.call_count, 1)
            first.refresh_from_db(); second.refresh_from_db()
            self.assertEqual((first.status, first.attempts, second.attempts), ('failed', 1, 0))
            self.assertTrue(first.last_error.startswith(UNKNOWN))
            if isinstance(error, GraphMailError):
                self.assertIn(f'HTTP {error.status_code}', first.last_error)
            self.resume()
            deliver_queued()
            first.refresh_from_db()
            self.assertEqual(first.attempts, 1)
            self.assertNotIn('secret', str(logs.output))
            self.assertNotIn(first.to_email, str(logs.output))
            OutboundEmail.objects.all().delete()

    def test_zero_backend_result_is_unknown(self):
        row = self.queued()
        with patch('django.core.mail.EmailMultiAlternatives.send', return_value=0):
            deliver_queued()
        row.refresh_from_db()
        self.assertEqual((row.status, row.last_error), ('failed', UNKNOWN))

    def test_stale_sending_is_failed_without_resending_and_releases_claim(self):
        stale = self.queued(status='sending', attempts=1, next_attempt_at=timezone.now() - timedelta(minutes=16))
        recent = self.queued(status='sending', attempts=1)
        EmailQueueState.objects.create(active_email=stale)
        with patch('training.notifications.send_message') as send:
            deliver_queued()
            send.assert_not_called()
        stale.refresh_from_db(); recent.refresh_from_db()
        self.assertEqual((stale.status, stale.last_error), ('failed', UNKNOWN))
        self.assertEqual(recent.status, 'sending')
        self.assertIsNone(EmailQueueState.objects.get().active_email_id)

    @override_settings(EMAIL_QUEUE_BATCH=2)
    def test_batch_limit_counts_only_send_attempts_not_expired_rows(self):
        for _ in range(3): self.queued(expires_at=timezone.now() - timedelta(seconds=1))
        for _ in range(3): self.queued()
        self.assertEqual(deliver_queued(), 2)
        self.assertEqual(OutboundEmail.objects.filter(status='queued').count(), 1)
        self.assertEqual(OutboundEmail.objects.filter(status='cancelled', attempts=0, last_error='Expired before delivery.').count(), 3)
        self.assertEqual(self.pause.call_count, 2)

    def test_session_expiry_is_cancelled(self):
        row = self.queued(expires_at=timezone.now() + timedelta(hours=1))
        with patch('training.notifications.timezone.now', return_value=timezone.now() + timedelta(hours=2)):
            self.assertEqual(deliver_queued(), 0)
        row.refresh_from_db()
        self.assertEqual((row.status, row.attempts, row.last_error), ('cancelled', 0, 'Expired before delivery.'))

    def test_time_budget(self):
        self.queued(); self.queued()
        with patch('training.notifications.monotonic', side_effect=[0, 0, 31]):
            self.assertEqual(deliver_queued(), 1)

    @override_settings(EMAIL_NOTIFICATIONS_ENABLED=False)
    def test_disabled_worker_idles(self):
        row = self.queued()
        with patch('training.notifications.send_message') as send:
            self.assertEqual(deliver_queued(), 0)
            send.assert_not_called()
        row.refresh_from_db()
        self.assertEqual(row.status, 'queued')

    def test_deleted_and_deactivated_recipients_cancelled(self):
        deleted = User.objects.create_user('deleted', email='gone@example.test')
        disabled = User.objects.create_user('disabled', is_active=False)
        rows = [self.queued(recipient_user=deleted), self.queued(recipient_user=disabled)]
        deleted.delete()
        self.assertEqual(deliver_queued(), 0)
        for row, reason in zip(rows, ('Recipient account no longer exists.', 'Recipient account is inactive.')):
            row.refresh_from_db()
            self.assertEqual((row.status, row.attempts, row.last_error), ('cancelled', 0, reason))

    def test_scheduler_survives_mail_failure_and_logs_class_only(self):
        from .management.commands.run_scheduler import scheduler_tick
        with (
            patch('training.management.commands.run_scheduler.call_command') as duties,
            patch('training.management.commands.run_scheduler.deliver_queued', side_effect=RuntimeError('secret')),
            self.assertLogs('training.notifications', level='WARNING') as logs,
        ):
            scheduler_tick(); scheduler_tick()
        self.assertEqual(duties.call_count, 2)
        self.assertIn('exception=RuntimeError', str(logs.output))
        self.assertNotIn('secret', str(logs.output))


@override_settings(**TEST_SETTINGS)
class EmailAdministrationTests(TestCase):
    def setUp(self):
        # Database users reset between tests; their process-local throttle keys must too.
        cache.clear()
        self.addCleanup(cache.clear)
        self.admin = User.objects.create_user('email-admin', email='admin@example.test', role='admin')
        self.user = User.objects.create_user('email-learner', email='learner@example.test')
        self.client = APIClient()
        self.client.force_authenticate(self.admin)

    def failed(self, **extra):
        return OutboundEmail.objects.create(kind='assignment', recipient_user=self.user, to_email=self.user.email,
            subject='Training', body_text='Training body', status='failed', **extra)

    @override_settings(EMAIL_DAILY_LIMIT=1)
    def test_daily_limit_reports_all_kinds_without_blocking_codes_or_tests(self):
        record_verification('sign_in_code', self.user.email, user=self.user)
        exam = make_exam(self.admin)
        invitation = self.client.post('/api/invitations/issue/', {
            'exam': exam.pk, 'key': self.user.email, 'require_email_verification': True,
        }, format='json').data
        self.client.force_authenticate(None)
        self.assertEqual(self.client.post('/api/auth/email/request/', {'email': self.user.email}, format='json').status_code, 200)
        token = invitation['url'].split('#')[1]
        self.assertEqual(self.client.post('/api/guest/exchange/', {'token': token}, format='json').status_code, 200)
        self.assertEqual(self.client.post('/api/guest/email/request/', {}, format='json').status_code, 200)
        self.client.force_authenticate(self.admin)
        result = self.client.post('/api/email/test/', {}, format='json')
        self.assertEqual(result.status_code, 200)
        self.assertTrue(result.data['accepted'])
        data = self.client.get('/api/email/').data
        self.assertEqual((data['sent_last_24_hours'], data['daily_limit'], data['daily_limit_reached']), (4, 1, True))
        self.assertEqual(EmailQueueState.objects.get().accepted_total, 4)
        self.assertEqual(len(mail.outbox), 3)
        self.assertIsNone(data['paused_until'])
        with override_settings(EMAIL_DAILY_LIMIT=0):
            data = self.client.get('/api/email/').data
            self.assertEqual((data['sent_last_24_hours'], data['daily_limit'], data['daily_limit_reached']), (4, 0, False))

    @override_settings(EMAIL_DAILY_LIMIT=1)
    def test_daily_limit_excludes_old_failed_and_unknown_messages(self):
        self.failed()
        OutboundEmail.objects.create(kind='test', to_email=self.admin.email, status='sent',
                                     sent_at=timezone.now() - timedelta(hours=25))
        data = self.client.get('/api/email/').data
        self.assertEqual((data['sent_last_24_hours'], data['daily_limit_reached']), (0, False))

    def test_admin_only_all_endpoints(self):
        row = self.failed()
        instructor = User.objects.create_user('email-instructor', role='instructor')
        for user in (None, self.user, instructor):
            self.client.force_authenticate(user)
            self.assertEqual(self.client.get('/api/email/').status_code, 403)
            for path in ('test', f'{row.pk}/retry', f'{row.pk}/cancel'):
                self.assertEqual(self.client.post(f'/api/email/{path}/', {}, format='json').status_code, 403)
        self.assertFalse(OutboundEmail.objects.filter(kind='test').exists())

    def test_test_email_own_address_rate_limit_and_success_log(self):
        for _ in range(3):
            result = self.client.post('/api/email/test/', {'to_email': 'outsider@example.test'}, format='json')
            self.assertEqual(result.status_code, 200)
            self.assertTrue(result.data['accepted'])
        self.assertEqual([message.to for message in mail.outbox], [[self.admin.email]] * 3)
        result = self.client.post('/api/email/test/', {}, format='json')
        self.assertEqual(result.status_code, 429)
        self.assertIn('Retry-After', result)
        self.assertEqual(OutboundEmail.objects.filter(kind='test', status='sent').count(), 3)
        OutboundEmail.objects.update(created_at=timezone.now() - timedelta(minutes=11))
        self.assertEqual(self.client.post('/api/email/test/', {}, format='json').status_code, 200)

    def test_test_email_uses_shared_layout_and_preserves_subject_and_text(self):
        self.assertEqual(self.client.post('/api/email/test/', {}, format='json').status_code, 200)
        row = OutboundEmail.objects.get(kind='test')
        self.assertEqual(row.subject, f"{BRAND['title']}: Test email")
        self.assertEqual(row.body_text, f"{BRAND['title']}\n\nThis is your requested test email.\n\n{BRAND['email_footer']}")
        self.assertEqual(row.body_html, render_email(title='Test email', next_step='This is your requested test email.',
                                                   footer=BRAND['email_footer'])[1])
        self.assertIn('>Test email</h1>', row.body_html)
        self.assertIn('width="600"', row.body_html)
        self.assertEqual(mail.outbox[0].alternatives[0][0], row.body_html)

    def test_test_failure_sanitized_and_counted_in_limit(self):
        with patch('training.email_views.send_message', side_effect=RuntimeError('secret token 123456')):
            for _ in range(3):
                result = self.client.post('/api/email/test/', {}, format='json')
                self.assertEqual(result.status_code, 503)
                self.assertEqual(result.data['error'], UNKNOWN)
        self.assertEqual(self.client.post('/api/email/test/', {}, format='json').status_code, 429)
        self.assertNotIn('secret', str(list(OutboundEmail.objects.values())))

    def test_test_missing_email(self):
        self.admin.email = ''; self.admin.save()
        self.assertEqual(self.client.post('/api/email/test/', {}, format='json').status_code, 400)
        self.assertFalse(OutboundEmail.objects.exists())

    def test_retry_cancel_and_races(self):
        row = self.failed(attempts=5)
        retry = f'/api/email/{row.pk}/retry/'
        self.assertEqual(self.client.post(retry, {}, format='json').status_code, 200)
        row.refresh_from_db()
        self.assertEqual((row.status, row.attempts), ('queued', 5))
        self.assertEqual(self.client.post(retry, {}, format='json').status_code, 400)
        self.assertEqual(self.client.post(f'/api/email/{row.pk}/cancel/', {}, format='json').status_code, 200)
        row.status = 'sending'; row.save()
        self.assertEqual(self.client.post(f'/api/email/{row.pk}/cancel/', {}, format='json').status_code, 400)

    def test_retry_renews_expiry_but_not_pause(self):
        row = self.failed(expires_at=timezone.now() - timedelta(days=1))
        record_outcome(GraphMailError('ignored', status_code=429))
        pause = EmailQueueState.objects.get().paused_until
        now = timezone.now()
        with patch('training.email_views.timezone.now', return_value=now):
            self.assertEqual(self.client.post(f'/api/email/{row.pk}/retry/', {}, format='json').status_code, 200)
        row.refresh_from_db()
        self.assertEqual(row.expires_at, now + timedelta(days=7))
        self.assertEqual(EmailQueueState.objects.get().paused_until, pause)

    def test_retry_refuses_deleted_or_inactive_account(self):
        row = self.failed()
        self.user.is_active = False; self.user.save()
        self.assertEqual(self.client.post(f'/api/email/{row.pk}/retry/', {}, format='json').status_code, 400)
        self.assertFalse(self.client.get('/api/email/').data['results'][0]['can_retry'])
        self.user.delete()
        self.assertEqual(self.client.post(f'/api/email/{row.pk}/retry/', {}, format='json').status_code, 400)
        self.assertFalse(self.client.get('/api/email/').data['results'][0]['can_retry'])

    def test_successful_administrator_test_ends_pause(self):
        record_outcome(GraphMailError('ignored', status_code=403))
        log = self.client.get('/api/email/').data
        self.assertIsNotNone(log['paused_until'])
        self.assertIn('HTTP 403', log['pause_reason'])
        self.assertEqual(self.client.post('/api/email/test/', {}, format='json').status_code, 200)
        self.assertIsNone(EmailQueueState.objects.get().paused_until)
        self.assertEqual(EmailQueueState.objects.get().consecutive_failures, 0)
        self.assertIsNone(self.client.get('/api/email/').data['paused_until'])

    def test_metadata_and_test_rows_not_retryable(self):
        record_verification('sign_in_code', self.user.email, error=TimeoutError())
        row = OutboundEmail.objects.get()
        self.assertEqual(self.client.post(f'/api/email/{row.pk}/retry/', {}, format='json').status_code, 400)
        self.assertFalse(self.client.get('/api/email/').data['results'][0]['can_retry'])

    def test_pagination_filter_and_no_bodies(self):
        for _ in range(22): self.failed()
        result = self.client.get('/api/email/?status=failed&page=2').data
        self.assertEqual((result['count'], result['page'], len(result['results'])), (22, 2, 2))
        self.assertNotIn('body_text', result['results'][0])
        self.assertNotIn('context', result['results'][0])
        self.assertEqual(result['sender'], settings.DEFAULT_FROM_EMAIL)
        self.assertEqual(result['failed'], 22)
        self.assertEqual(self.client.get('/api/email/?status=bogus').status_code, 400)

    def test_verification_failure_no_code_or_capability_stored(self):
        self.client.force_authenticate(None)
        with (
            patch('training.auth_views.secrets.randbelow', return_value=123456),
            patch('training.auth_views.send_mail', side_effect=OSError('secret 123456 https://example.test/invite#capability')),
            self.assertLogs('training.notifications', level='WARNING') as logs,
        ):
            response = self.client.post('/api/auth/email/request/', {'email': self.user.email}, format='json')
        self.assertEqual(response.status_code, 200)
        self.assertFalse(EmailCode.objects.exists())
        row = OutboundEmail.objects.get()
        self.assertEqual((row.kind, row.status, row.to_email), ('sign_in_code', 'failed', self.user.email))
        self.assertEqual((row.subject, row.body_text, row.body_html, row.context), ('', '', '', {}))
        combined = str(row.__dict__) + '\n'.join(logs.output)
        self.assertNotIn('123456', combined)
        self.assertNotIn('capability', combined)
        self.assertIn('OSError', combined)

    def test_guest_failure_metadata(self):
        exam = make_exam(self.admin)
        invitation = self.client.post('/api/invitations/issue/', {
            'exam': exam.pk, 'key': self.user.email, 'require_email_verification': True,
        }, format='json').data
        self.client.force_authenticate(None)
        token = invitation['url'].split('#')[1]
        self.assertEqual(self.client.post('/api/guest/exchange/', {'token': token}, format='json').status_code, 200)
        with patch('django.core.mail.send_mail', side_effect=TimeoutError('sensitive code')):
            result = self.client.post('/api/guest/email/request/', {}, format='json')
        self.assertEqual(result.status_code, 503)
        row = OutboundEmail.objects.get()
        self.assertEqual((row.kind, row.body_text, row.body_html), ('guest_verification', '', ''))
        self.assertNotIn(token, str(row.__dict__))

    def test_verification_success_remains_synchronous_and_metadata_only(self):
        self.client.force_authenticate(None)
        result = self.client.post('/api/auth/email/request/', {'email': self.user.email}, format='json')
        self.assertEqual(result.status_code, 200)
        self.assertEqual(len(mail.outbox), 1)
        row = OutboundEmail.objects.get()
        self.assertEqual((row.status, row.body_text, row.body_html), ('sent', '', ''))

    def test_error_allowlist(self):
        self.assertEqual(sanitized_error(GraphMailError('unsafe code 123456')), UNKNOWN)
        self.assertEqual(sanitized_error(GraphMailError('unsafe', status_code=403)), 'Graph mail request failed (HTTP 403).')

    @override_settings(EMAIL_NOTIFICATIONS_ENABLED=False)
    def test_pause_blocks_retry_but_keeps_test_and_verification(self):
        row = self.failed()
        self.assertEqual(self.client.post(f'/api/email/{row.pk}/retry/', {}, format='json').status_code, 400)
        self.assertEqual(self.client.post('/api/email/test/', {}, format='json').status_code, 200)
        self.client.force_authenticate(None)
        self.assertEqual(self.client.post('/api/auth/email/request/', {'email': self.user.email}, format='json').status_code, 200)
        self.assertEqual(len(mail.outbox), 2)

    def test_metadata_record_failure_preserves_auth_response(self):
        self.client.force_authenticate(None)
        with patch('training.notifications.OutboundEmail.objects.create', side_effect=RuntimeError('local failure')):
            result = self.client.post('/api/auth/email/request/', {'email': self.user.email}, format='json')
        self.assertEqual(result.status_code, 200)
        self.assertTrue(EmailCode.objects.exists())
        self.assertEqual(len(mail.outbox), 1)


@override_settings(**TEST_SETTINGS)
class ConcurrentEmailTests(TransactionTestCase):
    def setUp(self):
        # Database users reset between tests; their process-local throttle keys must too.
        cache.clear()
        self.addCleanup(cache.clear)
        if connection.vendor != 'postgresql':
            self.skipTest('PostgreSQL row locks required')

    def test_concurrent_claims_are_unique_and_committed(self):
        user = User.objects.create_user('concurrent-recipient')
        for _ in range(8):
            OutboundEmail.objects.create(kind='assignment', recipient_user=user, to_email='person@example.test', body_text='Learn')
        def claim(_):
            try:
                row = claim_next()
                self.assertFalse(connection.in_atomic_block)
                return row.pk if row else None
            finally:
                connections.close_all()
        with ThreadPoolExecutor(max_workers=4) as pool:
            claimed = list(pool.map(claim, range(8)))
        self.assertEqual(len([pk for pk in claimed if pk is not None]), 1)
        self.assertEqual(OutboundEmail.objects.filter(status='sending', attempts=1).count(), 1)
        row = OutboundEmail.objects.get(status='sending')
        with (
            patch('training.notifications.send_message', side_effect=GraphMailError('ignored', status_code=429)),
            mail.get_connection() as transport,
        ):
            deliver(row, transport)
        def paused_claim():
            try: return claim_next()
            finally: connections.close_all()
        with ThreadPoolExecutor(max_workers=1) as pool:
            self.assertIsNone(pool.submit(paused_claim).result(timeout=10))

    def test_locked_row_skipped(self):
        user = User.objects.create_user('lock-recipient')
        first = OutboundEmail.objects.create(kind='assignment', recipient_user=user, to_email='one@example.test', body_text='Learn')
        second = OutboundEmail.objects.create(kind='assignment', recipient_user=user, to_email='two@example.test', body_text='Learn')
        def claim():
            try: return claim_next().pk
            finally: connections.close_all()
        with transaction.atomic():
            OutboundEmail.objects.select_for_update().get(pk=first.pk)
            with ThreadPoolExecutor(max_workers=1) as pool:
                self.assertEqual(pool.submit(claim).result(timeout=10), second.pk)

    def test_test_email_limit_is_serialized_across_workers(self):
        admin = User.objects.create_user('concurrent-mail-admin', email='admin@example.test', role='admin')
        def send(_):
            try:
                client = APIClient()
                client.force_authenticate(admin)
                return client.post('/api/email/test/', {}, format='json').status_code
            finally:
                connections.close_all()
        with (
            patch('training.email_views.send_message'),
            ThreadPoolExecutor(max_workers=4) as pool,
        ):
            statuses = list(pool.map(send, range(4)))
        self.assertEqual(sorted(statuses), [200, 200, 200, 429])
        self.assertEqual(OutboundEmail.objects.filter(kind='test').count(), 3)



class CancelledRegistrationProofTests(TestCase):
    @override_settings(DEBUG=True, EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend',
                       EMAIL_NOTIFICATIONS_ENABLED=True, EMAIL_QUEUE_BATCH=20, EMAIL_DAILY_LIMIT=5000)
    def test_cancelled_registration_does_not_receive_meeting_link(self):
        from datetime import timedelta

        from django.core import mail
        from django.utils import timezone

        from .models import Course, CourseSession, OutboundEmail, User
        from .notifications import deliver_queued
        owner = User.objects.create_user('owner', role='course_creator')
        learner = User.objects.create_user('learner', email='learner@example.test')
        course = Course.objects.create(owner=owner, title='Online', published=True, delivery_mode='scheduled')
        session = CourseSession.objects.create(course=course, title='Morning',
            starts_at=timezone.now() + timedelta(days=1), ends_at=timezone.now() + timedelta(days=1, hours=1),
            meeting_url='https://meet.example.test/private')
        client = APIClient()
        client.force_authenticate(learner)
        enrolled = client.post(f'/api/courses/{course.pk}/enroll/', {'session': session.pk}, format='json')
        self.assertEqual(enrolled.status_code, 200)
        queued = OutboundEmail.objects.get(kind='enrollment_approved')
        self.assertIn(session.meeting_url, queued.body_text)
        cancelled = client.post(f'/api/courses/{course.pk}/cancel-registration/',
                                {'revision': enrolled.data['revision']}, format='json')
        self.assertEqual(cancelled.status_code, 200)
        deliver_queued()
        self.assertFalse(any(session.meeting_url in message.body for message in mail.outbox))


from .test_simple_training import TrainingFixture


@override_settings(**TEST_SETTINGS)
class QueuedNoticeAuditTests(TrainingFixture, TestCase):
    def test_removed_person_does_not_receive_old_confirmation(self):
        self.client.force_authenticate(self.user)
        response = self.client.post(self.root + 'enroll/', {'session': self.session.pk}, format='json')
        self.assertEqual(response.status_code, 200)
        mail = OutboundEmail.objects.get(kind='enrollment_approved')
        self.client.force_authenticate(self.owner)
        row = self.course.enrollments.get(user=self.user)
        response = self.client.post(self.root + f'enrollments/{row.pk}/review/',
            {'revision': row.revision, 'decision': 'removed', 'note': 'Removed'}, format='json')
        self.assertEqual(response.status_code, 200)
        claim_next()
        mail.refresh_from_db()
        self.assertEqual(mail.status, 'cancelled')

    def test_message_that_cannot_be_checked_does_not_stop_the_queue(self):
        now = timezone.now()
        bad = OutboundEmail.objects.create(kind='registered', recipient_user=self.user, to_email=self.user.email,
            subject='Notice', body_text='Notice', dedupe_key='unreadable', context={'enrollment_id': 'not-a-number'},
            next_attempt_at=now - timedelta(minutes=2))
        good = OutboundEmail.objects.create(kind='test', recipient_user=self.user, to_email=self.user.email,
            subject='Later', body_text='Later', dedupe_key='readable', next_attempt_at=now - timedelta(minutes=1))
        with self.assertLogs('training.notifications', level='ERROR'):
            first = claim_next()
        self.assertEqual((first.pk, first.status), (bad.pk, 'queued'))
        self.assertGreater(first.next_attempt_at, now + timedelta(minutes=10))
        second = claim_next()
        self.assertEqual((second.pk, second.status), (good.pk, 'sending'))

    def test_unpublished_course_does_not_send_queued_roster_mail(self):
        response = self.roster()
        self.assertEqual(response.status_code, 200)
        mail = OutboundEmail.objects.get(kind='registered')
        response = self.client.patch(self.root, {'published': False}, format='json')
        self.assertEqual(response.status_code, 200)
        claim_next()
        mail.refresh_from_db()
        self.assertNotEqual(mail.status, 'sending')

    def test_cancelled_assignment_does_not_send_queued_mail(self):
        from .models import LearningAssignment
        self.owner.role = 'course_creator'
        self.owner.save(update_fields=['role'])
        response = self.client.post('/api/assignments/', {'kind': 'course', 'target_id': self.course.pk,
            'audience': 'people', 'people': [self.user.pk]}, format='json')
        self.assertEqual(response.status_code, 201)
        mail = OutboundEmail.objects.get(kind='assignment')
        assignment = LearningAssignment.objects.get(user=self.user, course=self.course)
        response = self.client.post(f'/api/assignments/{assignment.pk}/cancel/', {}, format='json')
        self.assertEqual(response.status_code, 200)
        claim_next()
        mail.refresh_from_db()
        self.assertEqual(mail.status, 'cancelled')

    def test_changed_venue_invalidates_old_reminder(self):
        from datetime import timedelta

        from .reminders import produce_reminders
        self.course.reminders = True
        self.course.save(update_fields=['reminders'])
        self.session.starts_at = self.now + timedelta(hours=23)
        self.session.ends_at = self.now + timedelta(hours=24)
        self.session.save()
        self.seat()
        produce_reminders()
        mail = OutboundEmail.objects.get(kind='session_tomorrow')
        self.assertIn('Building C, Room 12', mail.body_text)
        response = self.client.patch(self.root + f'sessions/{self.session.pk}/',
            {'revision': self.session.revision, 'location': 'Building D, Room 5',
             'meeting_url': 'https://meet.example.test/new'}, format='json')
        self.assertEqual(response.status_code, 200)
        claim_next()
        mail.refresh_from_db()
        self.assertEqual(mail.status, 'sending')
        self.assertIn('Building D, Room 5', mail.body_text)
        self.assertIn('https://meet.example.test/new', mail.body_text)
        self.assertIn('https://meet.example.test/new', mail.body_html)


    def test_notice_claims_follow_current_state(self):
        row = self.seat()
        kinds = ('registered', 'enrollment_approved', 'request_received', 'session_changed',
                 'session_rescheduled', 'session_cancelled')
        for kind in kinds:
            for valid in (True, False):
                with self.subTest(kind=kind, valid=valid):
                    OutboundEmail.objects.all().delete()
                    EmailQueueState.objects.update(active_email=None)
                    row.status = 'pending' if kind == 'request_received' else 'approved'
                    if not valid:
                        row.status = 'removed'
                    row.save()
                    self.session.cancelled = kind == 'session_cancelled'
                    self.session.save()
                    OutboundEmail.objects.create(kind=kind, recipient_user=self.user, to_email=self.user.email,
                        subject='Notice', body_text='Notice', dedupe_key=f'{kind}-{valid}',
                        context={'enrollment_id': row.pk, 'session_id': self.session.pk})
                    claimed = claim_next()
                    self.assertEqual(claimed.status, 'sending' if valid else 'cancelled')
                    if not valid:
                        self.assertEqual(claimed.last_error, 'Notice no longer applies.')

    def test_assignment_deletion_and_reactivation(self):
        self.owner.role = 'course_creator'
        self.owner.save(update_fields=['role'])
        data = {'kind': 'course', 'target_id': self.course.pk, 'audience': 'people', 'people': [self.user.pk]}
        self.assertEqual(self.client.post('/api/assignments/', data, format='json').status_code, 201)
        assignment = LearningAssignment.objects.get(user=self.user, course=self.course)
        old = OutboundEmail.objects.get(kind='assignment')
        self.assertEqual(self.client.post(f'/api/assignments/{assignment.pk}/cancel/', {}, format='json').status_code, 200)
        self.assertEqual(self.client.post('/api/assignments/', data, format='json').status_code, 201)
        old.refresh_from_db()
        self.assertEqual(old.status, 'cancelled')
        self.assertEqual(claim_next().status, 'sending')
        EmailQueueState.objects.update(active_email=None)
        self.assertEqual(self.client.post(f'/api/assignments/{assignment.pk}/cancel/', {}, format='json').status_code, 200)
        self.assertEqual(self.client.post('/api/assignments/', data, format='json').status_code, 201)
        assignment.delete()
        self.assertEqual(claim_next().status, 'cancelled')

    def test_place_change_notifies_and_ignores_equivalent_places(self):
        self.seat()
        pending = User.objects.create_user('pending-place', email='pending@example.test')
        self.seat(person=pending, status='pending')
        response = self.client.patch(self.root + f'sessions/{self.session.pk}/',
            {'revision': self.session.revision, 'location': 'Building D'}, format='json')
        self.assertEqual(response.status_code, 200)
        notices = OutboundEmail.objects.filter(kind='session_rescheduled')
        self.assertEqual(notices.count(), 2)
        for notice in notices:
            self.assertIn('Your session details have been updated. Review the revised schedule and location below.', notice.body_text)
            self.assertIn('Building C, Room 12', notice.body_text)
            self.assertIn('Building D', notice.body_text)
            self.assertNotIn(', now ', notice.subject)
        self.session.refresh_from_db()
        self.client.patch(self.root + f'sessions/{self.session.pk}/',
            {'revision': self.session.revision, 'location': ' Building D '}, format='json')
        self.assertEqual(notices.count(), 2)
        self.course.venue = 'online'
        self.course.save(update_fields=['venue'])
        self.session.refresh_from_db()
        self.client.patch(self.root + f'sessions/{self.session.pk}/',
            {'revision': self.session.revision, 'location': 'Elsewhere'}, format='json')
        self.assertEqual(notices.count(), 2)

    def test_notice_session_release_and_legacy_context(self):
        row = self.seat()
        for kind in ('registered', 'enrollment_approved', 'request_received', 'session_changed',
                     'session_rescheduled', 'session_cancelled', 'enrollment_rejected',
                     'enrollment_removed', 'enrollment_cancelled', 'registration_cancelled'):
            for case in ('legacy', 'session_mismatch', 'unreleased'):
                with self.subTest(kind=kind, case=case):
                    OutboundEmail.objects.all().delete()
                    EmailQueueState.objects.update(active_email=None)
                    row.status = 'pending' if kind == 'request_received' else 'approved'
                    row.save()
                    self.session.cancelled = kind == 'session_cancelled'
                    self.session.save()
                    self.course.release_at = self.now + timedelta(days=1) if case == 'unreleased' else None
                    self.course.save()
                    context = {} if case == 'legacy' else {'enrollment_id': row.pk, 'session_id':
                        self.second.pk if case == 'session_mismatch' else self.session.pk}
                    OutboundEmail.objects.create(kind=kind, recipient_user=self.user, to_email=self.user.email,
                        subject='Notice', body_text='Notice', dedupe_key=f'{kind}-{case}', context=context)
                    gated = kind in ('registered', 'enrollment_approved', 'request_received', 'session_changed',
                                     'session_rescheduled', 'session_cancelled')
                    invalid = gated and (case == 'session_mismatch' or (case == 'unreleased' and
                        kind in ('registered', 'enrollment_approved', 'request_received', 'session_changed')))
                    self.assertEqual(claim_next().status, 'cancelled' if invalid else 'sending')

import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from unittest.mock import patch

from django.db import connection, connections
from django.test import TestCase, TransactionTestCase, override_settings
from django.utils import timezone
from ._test_helpers import APIClient

from .models import (
    Attempt,
    AttemptBudget,
    AuditEvent,
    Identity,
    Invitation,
    InvitationBatch,
    User,
)
from .services import finalize, hash_token, identity_for_user
from ._test_helpers import start_attempt
from .tests import make_exam


@override_settings(DEBUG=True)
class InvitationWorkflowTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user("organizer", role="admin")
        self.member = User.objects.create_user(
            "member",
            "member@example.com",
            employee_id="EMP101",
            display_name="Member One",
        )
        self.exam = make_exam(self.admin)
        self.client = APIClient()
        self.client.force_authenticate(self.admin)

    def payload(self, **changes):
        return {
            "exam": self.exam.pk,
            "csv": "key,verification_email\nEMP101,\nguest@example.com,\n",
            "request_id": str(uuid.uuid4()),
            "apply": False,
            **changes,
        }

    def bulk(self, payload):
        return self.client.post("/api/invitations/bulk/", payload, format="json")

    def test_guest_sees_pending_result_and_earlier_pass_from_the_same_history(self):
        exam = make_exam(self.admin, limit=3, essay=True)
        exam.starts_at = timezone.now() - timedelta(minutes=1)
        exam.ends_at = timezone.now() + timedelta(hours=2)
        exam.save()
        identity = Identity.objects.create(key='retake-guest@example.test', label='Synthetic guest')
        invitation = Invitation.objects.create(exam=exam, identity=identity, created_by=self.admin,
            token_hash=hash_token('retake-guest-token'), max_attempts=3, expires_at=timezone.now() + timedelta(days=1))
        guest = APIClient()
        response = guest.post('/api/guest/exchange/', {'token': 'retake-guest-token'}, format='json')
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.data['has_passed'])
        self.assertIsNone(response.data['last_result'])
        self.assertEqual(response.data['starts_at'], exam.starts_at)
        self.assertEqual(response.data['ends_at'], exam.ends_at)
        first = start_attempt(exam.pk, identity, invitation)
        finalize(first)
        pending = guest.get('/api/guest/exam/').data
        self.assertEqual(pending['last_result'], {'id': str(first.pk), 'status': 'pending_review', 'style': 'internal', 'score': None, 'passed': None})
        self.assertEqual(pending['remaining'], 2)
        self.assertEqual(pending['invitation_remaining'], 2)
        self.assertFalse(pending['has_passed'])
        # An authenticated account may be taking an invitation for a different identity.
        account_attempt = start_attempt(exam.pk, identity_for_user(self.member))
        finalize(account_attempt)
        Attempt.objects.filter(pk=account_attempt.pk).update(status='graded', score=80, passed=True)
        guest.force_authenticate(self.member)
        self.assertTrue(guest.get(f'/api/exams/{exam.pk}/').data['has_passed'])
        self.assertFalse(guest.get('/api/guest/exam/').data['has_passed'])
        response = guest.post('/api/guest/exam/', {}, format='json')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['number'], 2)
        second = Attempt.objects.get(pk=response.data['id'])
        self.assertEqual(guest.get(f'/api/attempts/{second.pk}/').status_code, 200)
        finalize(second)
        Attempt.objects.filter(pk=first.pk).update(status='graded', score=80, passed=True)
        result = guest.get('/api/guest/exam/').data
        self.assertTrue(result['has_passed'])
        self.assertEqual(result['last_result']['id'], str(second.pk))
        self.assertEqual(result['last_result']['status'], 'pending_review')
        self.assertIsNone(result['last_result']['score'])

    def test_guest_round_wait_keeps_invitation_limit_separate(self):
        exam = make_exam(self.admin, limit=1)
        exam.attempt_reset_minutes = 1
        exam.save()
        identity = Identity.objects.create(key='round-guest@example.test', label='Synthetic guest')
        invitation = Invitation.objects.create(exam=exam, identity=identity, created_by=self.admin,
            token_hash=hash_token('round-guest-token'), max_attempts=2, expires_at=timezone.now() + timedelta(days=1))
        guest = APIClient()
        self.assertEqual(guest.post('/api/guest/exchange/', {'token': 'round-guest-token'}, format='json').status_code, 200)
        attempt = start_attempt(exam.pk, identity, invitation)
        finalize(attempt)
        waiting = guest.get('/api/guest/exam/').data
        self.assertEqual(waiting['remaining'], 0)
        self.assertEqual(waiting['invitation_remaining'], 1)
        self.assertEqual(waiting['next_round_at'], attempt.graded_at + timedelta(minutes=1))
        with patch('django.utils.timezone.now', return_value=attempt.graded_at + timedelta(minutes=1)):
            ready = guest.get('/api/guest/exam/').data
            self.assertEqual(ready['remaining'], 1)
            self.assertEqual(ready['invitation_remaining'], 1)

    @override_settings(APP_ORIGIN="https://learn.example.test", APP_BASE_PATH="/training")
    def test_subpath_is_retained_in_single_batch_and_replayed_guest_links(self):
        one = self.client.post("/api/invitations/issue/", {
            "exam": self.exam.pk, "key": "single@example.com",
            "require_email_verification": False,
        }, format="json")
        self.assertEqual(one.status_code, 201, one.content)
        self.assertTrue(one.json()["url"].startswith("https://learn.example.test/training/invite#"))
        payload = self.payload(apply=True, require_email_verification=False)
        first = self.bulk(payload)
        replay = self.bulk(payload)
        self.assertEqual(first.status_code, 201, first.content)
        self.assertEqual(replay.status_code, 200, replay.content)
        self.assertEqual(first.json()["invitations"], replay.json()["invitations"])
        for invitation in first.json()["invitations"]:
            self.assertTrue(invitation["url"].startswith("https://learn.example.test/training/invite#"))

    def test_preview_validates_without_persisting_accounts_identities_or_links(self):
        before = Identity.objects.count()
        result = self.bulk(self.payload()).json()
        self.assertTrue(result["valid"], result)
        self.assertFalse(result["applied"])
        self.assertEqual(result["rows"][0]["verification_email"], self.member.email)
        self.assertEqual(result["rows"][0]["participant"], "Member One")
        self.assertEqual(Identity.objects.count(), before)
        self.assertFalse(Invitation.objects.exists())
        self.assertFalse(InvitationBatch.objects.exists())
        self.assertFalse(AuditEvent.objects.exists())
        self.assertEqual(User.objects.count(), 2)

    def test_alias_duplicates_and_invalid_rows_roll_back_entire_apply(self):
        data = self.payload(
            csv="key,verification_email\nfresh@example.com,\nEMP101,\n MEMBER@example.com,\nbad-address@,\n",
            apply=True,
        )
        result = self.bulk(data).json()
        self.assertFalse(result["valid"], result)
        self.assertTrue(result["rows"][2]["error"])
        self.assertTrue(result["rows"][3]["error"])
        self.assertFalse(Invitation.objects.exists())
        self.assertFalse(InvitationBatch.objects.exists())
        self.assertFalse(Identity.objects.exists())
        self.assertFalse(AuditEvent.objects.exists())

    def test_batch_replay_returns_same_links_and_preserves_identity_budget(self):
        identity = identity_for_user(self.member)
        AttemptBudget.objects.create(exam=self.exam, identity=identity, used=2)
        data = self.payload(apply=True, require_email_verification=False)
        response = self.bulk(data)
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(response["Cache-Control"], "no-store")
        first = response.json()
        self.assertEqual(Invitation.objects.count(), 2)
        self.assertEqual(InvitationBatch.objects.count(), 1)
        self.assertEqual(
            AuditEvent.objects.filter(action="invitation.created").count(), 2
        )
        again = self.bulk(data)
        self.assertEqual(again.status_code, 200, again.content)
        self.assertTrue(again.json()["replayed"])
        self.assertEqual(first["invitations"], again.json()["invitations"])
        self.assertEqual(Invitation.objects.count(), 2)
        self.assertEqual(
            AuditEvent.objects.filter(action="invitation.created").count(), 2
        )
        bound = next(
            row for row in first["invitations"] if row["identity_key"] == identity.key
        )
        self.assertEqual(bound["remaining_new_attempts"], 0)
        self.assertEqual(bound["state"], "exhausted")
        guest_link = next(row for row in first["invitations"] if row != bound)
        token = guest_link["url"].split("#")[1]
        self.assertEqual(
            Invitation.objects.get(pk=guest_link["id"]).token_hash, hash_token(token)
        )
        guest = APIClient()
        self.assertEqual(
            guest.post("/api/guest/exchange/", {"token": token}).status_code, 200
        )
        self.assertEqual(guest.post("/api/guest/exam/", {}).status_code, 200)
        self.assertEqual(
            AttemptBudget.objects.get(exam=self.exam, identity=identity).used, 2
        )
        history = self.client.get("/api/invitations/?page=1").json()
        self.assertEqual(history["count"], 2)
        self.assertNotIn(token, str(history))
        self.assertNotIn("url", history["results"][0])
        self.assertNotIn(token, str(list(AuditEvent.objects.values("detail"))))

    def test_replay_rejects_changed_payload_other_actor_expiry_and_secret_rotation(
        self,
    ):
        data = self.payload(apply=True)
        self.assertEqual(self.bulk(data).status_code, 201)
        self.assertEqual(self.bulk({**data, "days": 8}).status_code, 409)
        other = User.objects.create_user("second-admin", role="admin")
        self.client.force_authenticate(other)
        self.assertEqual(self.bulk(data).status_code, 409)
        self.client.force_authenticate(self.admin)
        with override_settings(SECRET_KEY="rotated-key-for-test-only"):
            self.assertEqual(self.bulk(data).status_code, 409)
        InvitationBatch.objects.update(
            created_at=timezone.now() - timedelta(minutes=11)
        )
        self.assertEqual(self.bulk(data).status_code, 409)
        self.assertEqual(Invitation.objects.count(), 2)

    def test_verification_defaults_on_and_account_key_requires_a_mailbox(self):
        response = self.bulk(self.payload(apply=True))
        self.assertTrue(
            all(
                row["require_email_verification"]
                for row in response.json()["invitations"]
            )
        )
        bad = self.bulk(self.payload(csv="key\ncontractor-no-email\n"))
        self.assertFalse(bad.json()["valid"])
        good = self.bulk(
            self.payload(
                csv="key,verification_email\ncontractor-no-email,contractor@example.com\n"
            )
        )
        self.assertTrue(good.json()["valid"])
        self.assertEqual(
            good.json()["rows"][0]["verification_email"], "contractor@example.com"
        )

    def test_csv_structure_limits_and_options_rejected(self):
        for csv in [
            "email\nworker@example.com\n",
            "key,key\na,b\n",
            "key,password\na,b\n",
            "key\n",
            'key\n"unterminated',
            "key\n" + "guest@example.com\n" * 201,
            "key\n" + "x" * 262145,
        ]:
            with self.subTest(csv=csv[:25]):
                self.assertEqual(self.bulk(self.payload(csv=csv)).status_code, 400)
        for changes in [
            {"max_attempts": 0},
            {"max_attempts": 1.5},
            {"days": 91},
            {"apply": True, "request_id": None},
        ]:
            self.assertEqual(self.bulk(self.payload(**changes)).status_code, 400)
        malformed = self.bulk(
            self.payload(csv="key,verification_email\na@example.com\n")
        )
        self.assertFalse(malformed.json()["valid"])
        self.assertFalse(InvitationBatch.objects.exists())

    def test_batch_permission_and_publication_enforced(self):
        self.exam.published = False
        self.exam.save()
        self.assertEqual(self.bulk(self.payload()).status_code, 400)
        self.exam.published = True
        self.exam.save()
        for role in ["learner", "instructor"]:
            self.client.force_authenticate(User.objects.create_user(role, role=role))
            self.assertEqual(self.bulk(self.payload(apply=True)).status_code, 403)
            self.assertEqual(
                self.client.get("/api/invitations/?page=1").status_code,
                403 if role == "learner" else 200,
            )
        self.assertFalse(InvitationBatch.objects.exists())

    def test_disabled_recipient_is_rejected_in_single_and_batch_issuance(self):
        self.member.is_active = False
        self.member.save()
        self.assertFalse(self.bulk(self.payload()).json()["valid"])
        response = self.client.post(
            "/api/invitations/issue/",
            {"exam": self.exam.pk, "key": "EMP101"},
            format="json",
        )
        self.assertEqual(response.status_code, 400)
        self.assertFalse(Invitation.objects.exists())

    def test_disabling_account_blocks_existing_guest_session_and_attempt(self):
        issued = self.client.post(
            "/api/invitations/issue/",
            {"exam": self.exam.pk, "key": "EMP101"},
            format="json",
        ).json()
        guest = APIClient()
        token = issued["url"].split("#")[1]
        self.assertEqual(
            guest.post("/api/guest/exchange/", {"token": token}).status_code, 200
        )
        attempt = guest.post("/api/guest/exam/", {}).json()
        User.objects.filter(pk=self.member.pk).update(is_active=False)
        self.assertEqual(guest.get("/api/guest/exam/").status_code, 403)
        self.assertEqual(guest.post("/api/guest/exam/", {}).status_code, 403)
        self.assertEqual(guest.get(f"/api/attempts/{attempt['id']}/").status_code, 403)
        self.assertEqual(
            guest.patch(
                f"/api/attempts/{attempt['id']}/",
                {"answers": {}, "answer_revision": 0},
                format="json",
            ).status_code,
            403,
        )
        self.assertEqual(
            APIClient().post("/api/guest/exchange/", {"token": token}).status_code, 403
        )
        history = self.client.get("/api/invitations/?page=1&status=blocked").json()
        self.assertEqual(history["count"], 1)
        self.assertEqual(AttemptBudget.objects.get().used, 0)

    def test_history_pagination_filters_and_manager_scope(self):
        rows = [
            {
                "exam": self.exam,
                "identity": identity_for_user(self.member),
                "token_hash": hash_token(str(number)),
                "created_by": self.admin,
                "expires_at": timezone.now() + timedelta(days=1),
            }
            for number in range(30)
        ]
        Invitation.objects.bulk_create([Invitation(**row) for row in rows])
        first = self.client.get(
            "/api/invitations/?page=1&page_size=7&search=EMP101"
        ).json()
        self.assertEqual(first["count"], 30)
        first = self.client.get(
            "/api/invitations/?page=1&page_size=7&search=member"
        ).json()
        second = self.client.get(
            "/api/invitations/?page=2&page_size=7&search=member"
        ).json()
        self.assertEqual(first["count"], 30)
        self.assertEqual(first["pages"], 5)
        self.assertEqual(len(first["results"]), 7)
        self.assertFalse(
            {row["id"] for row in first["results"]}
            & {row["id"] for row in second["results"]}
        )
        self.assertEqual(
            self.client.get("/api/invitations/?page=999&page_size=7").json()["page"], 5
        )
        self.assertIsInstance(self.client.get("/api/invitations/").json(), list)
        other = User.objects.create_user("trainer", role="instructor")
        self.client.force_authenticate(other)
        self.assertEqual(self.client.get("/api/invitations/?page=1").json()["count"], 0)
        self.assertEqual(
            self.client.post(
                f"/api/invitations/{first['results'][0]['id']}/revoke/", {}
            ).status_code,
            404,
        )

    def test_resume_only_status_and_idempotent_revoke_preserve_budget(self):
        data = self.payload(
            csv="key\nmember@example.com\n",
            apply=True,
            require_email_verification=False,
        )
        item = self.bulk(data).json()["invitations"][0]
        inv = Invitation.objects.get(pk=item["id"])
        attempt = start_attempt(self.exam.pk, inv.identity, inv)
        finalize(attempt)
        Attempt.objects.filter(pk=attempt.pk).update(status="in_progress", reopen_count=1)
        page = self.client.get("/api/invitations/?page=1&status=resume_only").json()
        self.assertEqual(page["count"], 1)
        self.assertEqual(page["results"][0]["remaining_new_attempts"], 0)
        for _ in range(2):
            self.assertEqual(
                self.client.post(f"/api/invitations/{inv.pk}/revoke/", {}).status_code,
                200,
            )
        self.assertEqual(
            AuditEvent.objects.filter(action="invitation.revoked").count(), 1
        )
        self.assertEqual(
            self.client.get("/api/invitations/?page=1&status=revoked").json()["count"],
            1,
        )
        self.assertEqual(AttemptBudget.objects.get().used, 1)


@override_settings(DEBUG=True)
class ConcurrentInvitationTests(TransactionTestCase):
    def test_simultaneous_batch_retries_issue_once(self):
        if connection.vendor != "postgresql":
            self.skipTest("Concurrent batch verification requires PostgreSQL.")
        admin = User.objects.create_user("batch-race", role="admin")
        exam = make_exam(admin)
        payload = {
            "exam": exam.pk,
            "csv": "key\none@example.com\ntwo@example.com\n",
            "apply": True,
            "request_id": str(uuid.uuid4()),
        }

        def issue(_):
            try:
                client = APIClient()
                client.force_authenticate(User.objects.get(pk=admin.pk))
                response = client.post("/api/invitations/bulk/", payload, format="json")
                return response.status_code, response.json()
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(issue, range(2)))
        self.assertEqual(sorted(status for status, _ in results), [200, 201])
        self.assertEqual(results[0][1]["invitations"], results[1][1]["invitations"])
        self.assertEqual(InvitationBatch.objects.count(), 1)
        self.assertEqual(Invitation.objects.count(), 2)


@override_settings(DEBUG=True)
class RoundRegressionTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user('audit-owner', role='instructor')
        self.learner = User.objects.create_user('audit-learner')
        self.client = APIClient()
        self.client.force_authenticate(self.learner)


    def test_invitation_renewal_uses_current_round_grade_time(self):
        exam = make_exam(self.owner, limit=1)
        exam.attempt_reset_minutes = 10
        exam.save()
        identity = identity_for_user(self.learner)
        now = timezone.now()
        invite = Invitation.objects.create(exam=exam, identity=identity, created_by=self.owner,
                                           token_hash=hash_token('audit-round'), max_attempts=5,
                                           expires_at=now + timedelta(days=1))
        first = start_attempt(exam.pk, identity, invite)
        finalize(first)
        with patch('django.utils.timezone.now', return_value=now + timedelta(minutes=11)):
            second = start_attempt(exam.pk, identity, invite)
            finalize(second)
        self.client.force_authenticate(self.owner)
        with patch('django.utils.timezone.now', return_value=now + timedelta(minutes=19)):
            reviewed = self.client.post(f'/api/results/{first.pk}/review/', {'grades': {}}, format='json')
            self.assertEqual(reviewed.status_code, 200, reviewed.data)
        with patch('django.utils.timezone.now', return_value=now + timedelta(minutes=22)):
            response = self.client.get('/api/invitations/', {'exam': exam.pk})
            self.assertEqual(response.status_code, 200, response.data)
            self.assertEqual(response.data[0]['remaining_new_attempts'], 1)


@override_settings(DEBUG=True, EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
class GeneralInvitationTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user('general-owner', role='admin')
        self.exam = make_exam(self.owner, limit=3)
        self.manager = APIClient()
        self.manager.force_authenticate(self.owner)

    def create_link(self, **changes):
        response = self.manager.post('/api/general-invitations/', {
            'exam': self.exam.pk, **changes,
        }, format='json')
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(response['Cache-Control'], 'no-store')
        return response.json()

    def exchange(self, link, client=None):
        client = client or APIClient()
        response = client.post('/api/guest/exchange/', {'token': link['url'].split('#')[1]}, format='json')
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json(), {'email_required': True, 'title': self.exam.title, 'style': 'internal'})
        return client

    def send_code(self, client, email='visitor@example.com'):
        import re
        from django.core import mail
        response = client.post('/api/guest/email/request/', {'email': email}, format='json')
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(mail.outbox[-1].to, [email.strip().casefold()])
        return re.search(r'\b\d{6}\b', mail.outbox[-1].body).group()

    def verify(self, client, code):
        return client.post('/api/guest/email/verify/', {'code': code}, format='json')

    def enter(self, link, email='visitor@example.com'):
        client = self.exchange(link)
        response = self.verify(client, self.send_code(client, email))
        self.assertEqual(response.status_code, 200, response.content)
        return client, response.json()

    def test_g1_complete_general_invitation_flow(self):
        from django.core import mail
        from .runtime_settings import verification_brand
        link = self.create_link()
        self.assertEqual(set(link), {'id', 'exam', 'exam_title', 'max_attempts',
            'revoked', 'created_at', 'state', 'participants', 'url', 'materials', 'own_rules',
            'starts_at', 'ends_at', 'effective_ends_at', 'attempt_reset_minutes', 'retry_interval_minutes'})
        self.assertEqual(len(link['url'].split('#')[1]), 64)
        self.assertEqual(link['state'], 'active')
        self.assertEqual(link['participants'], 0)
        event = AuditEvent.objects.get(action='invitation.general_created')
        self.assertEqual(str(event.target), link['id'])
        self.assertEqual(event.detail, {'exam': self.exam.pk})
        client = self.exchange(link)
        self.assertEqual(client.get('/api/guest/exam/').json(), {'email_required': True, 'title': self.exam.title, 'style': 'internal'})
        before = Identity.objects.count()
        code = self.send_code(client, ' Visitor@Example.com ')
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[-1].subject, f'{verification_brand()} exam verification')
        self.assertEqual(Identity.objects.count(), before)
        self.assertFalse(Invitation.objects.exists())
        response = self.verify(client, code)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertTrue(response.json()['general'])
        self.assertEqual(response.json()['recipient'], 'visitor@example.com')
        self.assertEqual(client.post('/api/guest/exam/', {}, format='json').status_code, 200)
        history = self.manager.get('/api/invitations/?page=1').json()
        self.assertEqual(history['count'], 1)
        self.assertEqual(history['results'][0]['general'], link['id'])
        listed = self.manager.get('/api/general-invitations/')
        self.assertEqual(listed['Cache-Control'], 'no-store')
        self.assertEqual(listed.json()[0]['participants'], 1)
        self.assertEqual(listed.json()[0]['url'], link['url'])

    def test_g2_people_have_separate_budgets_and_returning_person_resumes(self):
        link = self.create_link(own_rules=True, max_attempts=2, attempt_reset_minutes=0, retry_interval_minutes=0)
        first, _ = self.enter(link)
        attempt = first.post('/api/guest/exam/', {}, format='json').json()
        second, info = self.enter(link, 'second@example.com')
        self.assertEqual(info['remaining'], 2)
        other = second.post('/api/guest/exam/', {}, format='json').json()
        self.assertNotEqual(other['id'], attempt['id'])
        returned, info = self.enter(link, 'VISITOR@example.com')
        self.assertIsNone(info['active_attempt_id'])
        self.assertEqual(info['remaining'], 2)
        self.assertEqual(returned.post('/api/guest/exam/', {}, format='json').json()['id'], attempt['id'])
        self.assertEqual(Invitation.objects.count(), 2)
        self.assertEqual(AttemptBudget.objects.count(), 2)
        self.assertEqual(AuditEvent.objects.filter(action='invitation.created').count(), 2)

    def test_g3_own_attempt_rule_replaces_exam_limit(self):
        link = self.create_link(own_rules=True, max_attempts=1, attempt_reset_minutes=0, retry_interval_minutes=0)
        first, _ = self.enter(link)
        attempt = Attempt.objects.get(pk=first.post('/api/guest/exam/', {}, format='json').json()['id'])
        finalize(attempt)
        self.assertEqual(first.post('/api/guest/exam/', {}, format='json').status_code, 403)
        second, info = self.enter(link, 'second@example.com')
        self.assertEqual(info['remaining'], 1)
        self.assertEqual(second.post('/api/guest/exam/', {}, format='json').status_code, 200)
        self.exam.max_attempts = 1
        self.exam.save()
        larger = self.create_link(own_rules=True, max_attempts=3, attempt_reset_minutes=0, retry_interval_minutes=0)
        third, _ = self.enter(larger, 'third@example.com')
        attempt = Attempt.objects.get(pk=third.post('/api/guest/exam/', {}, format='json').json()['id'])
        finalize(attempt)
        self.assertEqual(third.get('/api/guest/exam/').json()['remaining'], 2)
        self.assertIsNone(third.get('/api/guest/exam/').json()['invitation_remaining'])
        self.assertEqual(third.post('/api/guest/exam/', {}, format='json').status_code, 200)

    def test_g4_email_matches_accounts_including_disabled_but_never_aliases(self):
        link = self.create_link()
        account = User.objects.create_user('employee', email='MEMBER@example.com')
        guest, _ = self.enter(link, 'member@example.com')
        attempt = Attempt.objects.get(pk=guest.post('/api/guest/exam/', {}, format='json').json()['id'])
        self.assertEqual(attempt.identity, identity_for_user(account))
        disabled = User.objects.create_user('disabled', email='disabled@example.com', is_active=False)
        guest = self.exchange(link)
        response = self.verify(guest, self.send_code(guest, disabled.email))
        self.assertEqual(response.status_code, 403)
        self.assertIn('This participant account is disabled.', str(response.data))
        self.assertNotIn('guest_invitation', guest.session)
        for field in ('username', 'employee_id'):
            email = f'{field}@example.com'
            user = User.objects.create_user(**({'username': 'other'} if field == 'employee_id' else {}),
                                           **{field: email}, email='')
            guest, _ = self.enter(link, email)
            inv = Invitation.objects.get(pk=guest.session['guest_invitation'])
            self.assertNotEqual(inv.identity.user_id, user.pk)
            self.assertEqual(inv.identity.key, 'email:' + email)

    def test_g5_revoke_stops_sessions_and_permissions_are_scoped(self):
        link = self.create_link()
        guest, _ = self.enter(link)
        other, _ = self.enter(link, 'second@example.com')
        other_manager = User.objects.create_user('other-manager', role='instructor')
        self.manager.force_authenticate(other_manager)
        self.assertEqual(self.manager.get('/api/general-invitations/').json(), [])
        self.assertIn(self.manager.post('/api/general-invitations/', {'exam': self.exam.pk}, format='json').status_code, (403, 404))
        self.assertIn(self.manager.post(f"/api/general-invitations/{link['id']}/revoke/", {}).status_code, (403, 404))
        self.manager.force_authenticate(self.owner)
        # One person can be disabled separately; re-verification must not restore them.
        inv = Invitation.objects.get(pk=guest.session['guest_invitation'])
        self.assertEqual(self.manager.post(f'/api/invitations/{inv.pk}/revoke/', {}).status_code, 200)
        returned = self.exchange(link)
        self.assertEqual(self.verify(returned, self.send_code(returned)).status_code, 403)
        self.assertEqual(other.get('/api/guest/exam/').status_code, 200)
        for _ in range(2):
            self.assertEqual(self.manager.post(f"/api/general-invitations/{link['id']}/revoke/", {}).json(), {'ok': True})
        # The repeated call changes nothing, so it leaves no second audit row.
        self.assertEqual(list(AuditEvent.objects.filter(action='invitation.general_revoked').order_by('pk').values_list('detail', flat=True)),
                         [{'exam': self.exam.pk, 'invitations': 1}])
        self.assertFalse(Invitation.objects.filter(revoked=False).exists())
        self.assertEqual(other.get('/api/guest/exam/').status_code, 403)
        self.assertEqual(APIClient().post('/api/guest/exchange/', {'token': link['url'].split('#')[1]}, format='json').status_code, 403)
        row = self.manager.get('/api/general-invitations/').json()[0]
        self.assertEqual(row['state'], 'revoked')
        self.assertIsNone(row['url'])
        self.assertTrue(all(row['state'] == 'revoked' for row in self.manager.get('/api/invitations/').json()))

    def test_g6_link_expiry_is_rechecked_on_exchange_request_and_verify(self):
        from .models import GeneralInvitation
        link = self.create_link()
        GeneralInvitation.objects.filter(pk=link['id']).update(own_rules=True, expires_at=timezone.now() + timedelta(minutes=1))
        guest = self.exchange(link)
        code = self.send_code(guest)
        expiry = GeneralInvitation.objects.get(pk=link['id']).expires_at
        with patch('django.utils.timezone.now', return_value=expiry):
            self.assertEqual(APIClient().post('/api/guest/exchange/', {'token': link['url'].split('#')[1]}, format='json').status_code, 403)
            self.assertEqual(guest.get('/api/guest/exam/').status_code, 403)
            self.assertEqual(guest.post('/api/guest/email/request/', {'email': 'visitor@example.com'}, format='json').status_code, 403)
            self.assertEqual(self.verify(guest, code).status_code, 403)
            row = self.manager.get('/api/general-invitations/').json()[0]
            self.assertEqual(row['state'], 'expired')
            self.assertIsNone(row['url'])
        self.assertFalse(Invitation.objects.exists())

    def test_g7_wrong_expired_replaced_and_cross_session_codes(self):
        from .models import GuestEmailChallenge
        link = self.create_link()
        guest = self.exchange(link)
        self.assertEqual(self.verify(guest, '123456').status_code, 400)
        code = self.send_code(guest)
        for _ in range(5):
            self.assertEqual(self.verify(guest, 'wrong').status_code, 400)
        self.assertEqual(GuestEmailChallenge.objects.get().failures, 5)
        self.assertEqual(self.verify(guest, code).status_code, 400)
        code = self.send_code(guest)
        expires = GuestEmailChallenge.objects.get().expires_at
        with patch('django.utils.timezone.now', return_value=expires):
            self.assertEqual(self.verify(guest, code).status_code, 400)
        with patch('training.views.secrets.randbelow', return_value=123456):
            old = self.send_code(guest)
        with patch('training.views.secrets.randbelow', return_value=654321):
            code = self.send_code(guest, 'replacement@example.com')
        self.assertEqual(GuestEmailChallenge.objects.filter(general_id=link['id']).count(), 1)
        self.assertEqual(self.verify(guest, old).status_code, 400)
        other = self.exchange(link)
        self.send_code(other, 'other@example.com')
        self.assertEqual(self.verify(other, code).status_code, 400)
        self.assertEqual(self.verify(guest, code).status_code, 200)
        self.assertEqual(Invitation.objects.get().verification_email, 'replacement@example.com')
        self.assertEqual(self.verify(guest, code).status_code, 404)

    def test_g8_mailbox_limit_spans_links_without_a_second_network_count(self):
        from django.core import mail
        from .models import AuthRate
        link = self.create_link()
        second = self.create_link()
        guest = self.exchange(link)
        for _ in range(5):
            self.send_code(guest)
        other = self.exchange(second)
        response = other.post('/api/guest/email/request/', {'email': ' VISITOR@example.com '}, format='json')
        self.assertEqual(response.status_code, 429)
        self.assertIn('Retry-After', response)
        self.assertEqual(len(mail.outbox), 5)
        self.send_code(other, 'other@example.com')
        import hashlib
        network_key = hashlib.sha256(b'network:127.0.0.1').hexdigest()
        self.assertEqual(AuthRate.objects.get(pk=network_key).count, 7)
        with patch('django.utils.timezone.now', return_value=timezone.now() + timedelta(minutes=10, seconds=1)):
            self.send_code(other)

    def test_g9_mail_off_prevents_creation_and_exchange(self):
        link = self.create_link()
        with patch('training.general_invitations.mail_enabled', return_value=False):
            response = self.manager.post('/api/general-invitations/', {'exam': self.exam.pk}, format='json')
            self.assertEqual(response.status_code, 400)
            self.assertIn('Email is off.', str(response.data))
            response = APIClient().post('/api/guest/exchange/', {'token': link['url'].split('#')[1]}, format='json')
            self.assertEqual(response.status_code, 400)
            self.assertIn('Email is off.', str(response.data))

    def test_g10_invalid_missing_and_long_addresses_do_not_send(self):
        from django.core import mail
        guest = self.exchange(self.create_link())
        for data in ({}, {'email': ''}, {'email': 'invalid'}, {'email': 'a' * 255 + '@example.com'}, {'email': None}):
            response = guest.post('/api/guest/email/request/', data, format='json')
            self.assertEqual(response.status_code, 400)
            self.assertIn('Enter a valid email address.', str(response.data))
        self.assertEqual(len(mail.outbox), 0)
        self.assertFalse(Identity.objects.exists())
        self.assertFalse(Invitation.objects.exists())

    def test_g12_both_personal_link_flows_and_pending_state_reset(self):
        general_guest = self.exchange(self.create_link())
        for required in (False, True):
            token = f'personal-{required}'
            inv = Invitation.objects.create(exam=self.exam,
                identity=Identity.objects.create(key=token, label=token),
                token_hash=hash_token(token), created_by=self.owner,
                expires_at=timezone.now() + timedelta(days=1),
                require_email_verification=required, verification_email='personal@example.com' if required else '')
            response = general_guest.post('/api/guest/exchange/', {'token': token}, format='json')
            self.assertEqual(response.status_code, 200)
            self.assertNotIn('guest_pending_general', general_guest.session)
            if required:
                response = general_guest.post('/api/guest/email/request/', {}, format='json')
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json(), {'detail': 'A verification code has been sent to the invited recipient.'})
                import re
                from django.core import mail
                response = self.verify(general_guest, re.search(r'\b\d{6}\b', mail.outbox[-1].body).group())
            self.assertEqual(response.status_code, 200)
            self.assertFalse(response.json()['general'])
            self.assertEqual(general_guest.session['guest_invitation'], str(inv.pk))
            self.assertEqual(general_guest.post('/api/guest/exam/', {}, format='json').status_code, 200)

    def test_long_valid_email_is_preserved_as_identity_label(self):
        email = 'a' * 64 + '@' + 'b' * 63 + '.' + 'c' * 63 + '.' + 'd' * 61
        self.assertEqual(len(email), 254)
        _, info = self.enter(self.create_link(), email)
        self.assertEqual(info['recipient'], email)
        self.assertEqual(Invitation.objects.get().identity.label, email)

    def test_previous_release_can_insert_challenge_without_new_columns(self):
        from .models import GuestEmailChallenge
        guest, _ = self.enter(self.create_link())
        inv = Invitation.objects.get(pk=guest.session['guest_invitation'])
        challenge_id = uuid.uuid4()
        with connection.cursor() as cursor:
            cursor.execute(
                'INSERT INTO training_guestemailchallenge '
                '(id, invitation_id, digest, expires_at, failures) VALUES (%s, %s, %s, %s, %s)',
                [challenge_id.hex, inv.pk.hex, '0' * 64, timezone.now() + timedelta(minutes=10), 0],
            )
        challenge = GuestEmailChallenge.objects.get(pk=challenge_id)
        self.assertEqual(challenge.email, '')
        self.assertIsNone(challenge.general_id)
        self.assertEqual(challenge.invitation_id, inv.pk)

    def test_mail_failure_is_recorded_without_granting_access(self):
        from .models import GuestEmailChallenge
        guest = self.exchange(self.create_link())
        with patch('django.core.mail.send_mail', side_effect=OSError('synthetic failure')), \
                patch('training.notifications.record_verification') as record:
            response = guest.post('/api/guest/email/request/', {'email': 'visitor@example.com'}, format='json')
        self.assertEqual(response.status_code, 503)
        self.assertIn('Email delivery failed. Please try again or contact the organizer.', str(response.data))
        self.assertEqual(record.call_args.args, ('guest_verification', 'visitor@example.com'))
        self.assertIn('error', record.call_args.kwargs)
        self.assertFalse(GuestEmailChallenge.objects.exists())
        self.assertNotIn('guest_challenge', guest.session)
        self.assertFalse(Identity.objects.exists())
        self.assertFalse(Invitation.objects.exists())
        self.assertEqual(self.verify(guest, self.send_code(guest)).status_code, 200)

    def test_manager_options_defaults_and_validation(self):
        link = self.create_link()
        self.assertFalse(link['own_rules'])
        from .models import GeneralInvitation
        obj = GeneralInvitation.objects.get(pk=link['id'])
        self.assertIsNone(obj.expires_at)
        self.assertEqual(obj.token_hash, hash_token(link['url'].split('#')[1]))
        for options in ({'max_attempts': 0}, {'retry_interval_minutes': 525601}, {'days': 0}, {'days': 91}):
            self.assertEqual(self.manager.post('/api/general-invitations/', {'exam': self.exam.pk, 'own_rules': True, **options}, format='json').status_code, 400)
        self.manager.force_authenticate(User.objects.create_user('general-learner'))
        self.assertEqual(self.manager.get('/api/general-invitations/').status_code, 403)


@override_settings(DEBUG=True, EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
class ConcurrentGeneralInvitationTests(TransactionTestCase):
    def test_g11_two_verifications_of_same_address_issue_one_invitation(self):
        if connection.vendor != 'postgresql':
            self.skipTest('Concurrent general verification requires PostgreSQL row locks.')
        import re
        from threading import Barrier
        from django.core import mail
        owner = User.objects.create_user('general-race-owner', role='admin')
        exam = make_exam(owner)
        manager = APIClient()
        manager.force_authenticate(owner)
        link = manager.post('/api/general-invitations/', {'exam': exam.pk}, format='json').json()
        clients = []
        for _ in range(2):
            guest = APIClient()
            self.assertEqual(guest.post('/api/guest/exchange/', {'token': link['url'].split('#')[1]}, format='json').status_code, 200)
            self.assertEqual(guest.post('/api/guest/email/request/', {'email': 'race@example.com'}, format='json').status_code, 200)
            clients.append((guest, re.search(r'\b\d{6}\b', mail.outbox[-1].body).group()))
        barrier = Barrier(2)

        def verify(pair):
            try:
                guest, code = pair
                barrier.wait(timeout=10)
                return guest.post('/api/guest/email/verify/', {'code': code}, format='json').status_code
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(list(pool.map(verify, clients)), [200, 200])
        self.assertEqual(Invitation.objects.count(), 1)
        self.assertEqual(Identity.objects.count(), 1)
        self.assertEqual({guest.session['guest_invitation'] for guest, _ in clients}, {str(Invitation.objects.get().pk)})

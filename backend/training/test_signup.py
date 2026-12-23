import re
from datetime import timedelta
from unittest.mock import patch

from django.core import mail
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from .brand import BRAND
from .models import EmailCode, Identity, User


@override_settings(
    DEBUG=True,
    EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
    EMAIL_ALLOWED_DOMAINS=[],
    ENTRA_TENANT_ID="",
    ENTRA_CLIENT_ID="",
    ENTRA_CLIENT_SECRET="",
    GOOGLE_CLIENT_ID="",
    GOOGLE_CLIENT_SECRET="",
    AUTH_ACCOUNT_LIMIT=100,
    AUTH_NETWORK_LIMIT=100,
)
class RegistrationTests(TestCase):
    url = "/api/auth/register/"
    address = "new@example.com"

    def setUp(self):
        managed = patch.dict(BRAND, {"managed_identity": False})
        managed.start()
        self.addCleanup(managed.stop)
        self.admin = User.objects.create_user("admin", role="admin")
        self.settings_client = APIClient()
        self.settings_client.force_authenticate(self.admin)
        self.client = APIClient()

    def domains(self, *domains):
        return self.settings_client.put(
            "/api/settings/registration/", {"domains": list(domains)}, format="json"
        )

    def register(self, **extra):
        return self.client.post(
            self.url, {"email": self.address, **extra}, format="json"
        )

    def send(self):
        self.assertEqual(self.register().status_code, 200)
        return re.search(r"\b[0-9]{6}\b", mail.outbox[-1].body)[0]

    def test_disabled_managed_and_scoped_domains(self):
        self.assertFalse(
            self.client.get("/api/auth/session/").data["registration_enabled"]
        )
        self.assertEqual(self.register().status_code, 403)
        self.assertEqual(self.domains("*.example.com").status_code, 400)
        self.assertEqual(self.domains("EXAMPLE.COM").status_code, 200)
        self.assertTrue(
            self.client.get("/api/auth/session/").data["registration_enabled"]
        )
        self.assertEqual(self.register(email="name@sub.example.com").status_code, 200)
        self.assertFalse(mail.outbox)
        with patch.dict(BRAND, {"managed_identity": True}):
            self.assertEqual(self.domains("other.org").status_code, 409)
            self.assertEqual(self.register().status_code, 403)
        with self.settings(ENTRA_CLIENT_ID="managed"):
            self.assertEqual(self.register().status_code, 403)
        self.settings_client.force_authenticate(
            User.objects.create_user("not-admin", role="instructor")
        )
        self.assertEqual(self.domains().status_code, 403)

    def test_activation_resend_and_no_auto_provision_before_verification(self):
        self.domains("example.com")
        with patch(
            "training.signup.secrets.randbelow", side_effect=[123456, 654321]
        ):
            old = self.send()
            code = self.send()
        self.assertFalse(User.objects.filter(email=self.address).exists())
        self.assertEqual(self.register(code=old, display_name="學員").status_code, 400)
        self.assertEqual(
            self.register(code=code, display_name="學員", role="admin").status_code, 400
        )
        self.assertEqual(self.register(code=code, display_name="學員").status_code, 201)
        user = User.objects.get(email=self.address)
        self.assertEqual(
            (user.role, user.employment, user.is_staff, user.has_usable_password()),
            ("learner", "contractor", False, False),
        )
        self.assertEqual(Identity.objects.get(user=user).key, "email:" + self.address)
        self.assertFalse(EmailCode.objects.filter(email=self.address).exists())
        self.assertEqual(
            self.client.get("/api/auth/session/").data["user"]["id"], user.id
        )
        self.client.logout()
        self.assertEqual(
            self.register(code=code, display_name="Again").status_code, 400
        )
        self.assertEqual(self.register().status_code, 200)
        self.assertEqual(len(mail.outbox), 2)

    def test_failures_expiry_and_admin_revocation(self):
        self.domains("example.com")
        code = self.send()
        for _ in range(5):
            self.assertEqual(
                self.register(
                    code="000001" if code != "000001" else "000002", display_name="X"
                ).status_code,
                400,
            )
        self.assertEqual(self.register(code=code, display_name="X").status_code, 400)
        code = self.send()
        EmailCode.objects.filter(email=self.address).update(
            expires_at=timezone.now() - timedelta(seconds=1)
        )
        self.assertEqual(self.register(code=code, display_name="X").status_code, 400)
        code = self.send()
        self.domains()
        self.assertEqual(self.register(code=code, display_name="X").status_code, 403)
        self.domains("example.com")
        self.assertEqual(self.register(code=code, display_name="X").status_code, 400)
        self.assertFalse(User.objects.filter(email=self.address).exists())

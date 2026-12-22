from importlib import import_module

from django.apps import apps
from django.db import connection
from django.test import TestCase
from rest_framework.test import APIClient

from .models import ResultsFolderAccount, SystemSettings, User


class OptionsUpgradeTests(TestCase):
    def test_existing_folder_integration_survives_upgrade_without_enabling_new_sites(self):
        migration = import_module('training.migrations.0040_system_settings_options')
        migration.preserve_delivery(apps, connection.schema_editor())
        self.assertFalse(SystemSettings.objects.exists())
        ResultsFolderAccount.objects.create(account='test')
        migration.preserve_delivery(apps, connection.schema_editor())
        settings = SystemSettings.objects.get()
        self.assertTrue(settings.options['as400_results'])
        settings.options = {'as400_results': False, 'duplicate': False}
        settings.save()
        migration.preserve_delivery(apps, connection.schema_editor())
        self.assertEqual(SystemSettings.objects.get().options, settings.options)

    def test_malformed_options_cannot_break_login_or_prevent_repair(self):
        SystemSettings.objects.create(options=['legacy'])
        client = APIClient()
        response = client.get('/api/auth/session/')
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.data['options']['as400_results'])
        client.force_authenticate(User.objects.create_user('owner', role='admin'))
        response = client.put('/api/settings/options/', {'duplicate': False}, format='json')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(SystemSettings.objects.get().options, {'duplicate': False})

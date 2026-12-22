from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TestCase

from .models import Course, ScormPackage, ScormState, User


class ScormUpgradeTest(TestCase):
    def test_old_worker_can_upload_and_save_while_new_worker_is_deployed(self):
        old = MigrationExecutor(connection).loader.project_state([('training', '0041_course_starter_key')]).apps
        owner = User.objects.create_user('previous-author')
        course = Course.objects.create(title='Old writer', owner=owner)
        package = old.get_model('training', 'ScormPackage').objects.create(
            course_id=course.pk, version='1.2', title='Package', launch_path='start.html',
        )
        old.get_model('training', 'ScormState').objects.create(
            user_id=owner.pk, package_id=package.pk, cmi={'cmi.core.lesson_location': '2'},
        )
        self.assertEqual(ScormPackage.objects.get(pk=package.pk).manifest, {})
        state = ScormState.objects.get(package_id=package.pk)
        self.assertEqual(state.feedback, '')
        self.assertEqual(state.cmi['cmi.core.lesson_location'], '2')

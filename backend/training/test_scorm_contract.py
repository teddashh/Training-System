import io
import json
import zipfile
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import parse_qs, urlsplit

from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.exceptions import ValidationError
from rest_framework.test import APIClient

from .models import Course, Enrollment, ScormPackage, ScormSession, ScormState, User
from .scorm import inspect_package


def bundle(xml, *paths):
    data = io.BytesIO()
    with zipfile.ZipFile(data, 'w') as archive:
        archive.writestr('imsmanifest.xml', xml)
        for name in paths:
            archive.writestr(name, 'course')
    data.name = 'example.zip'
    data.seek(0)
    return data


MANIFEST = """<manifest xml:base="lesson/" xmlns:adlcp="urn:adl" xmlns:imsss="urn:seq">
<metadata><schemaversion>2004 4th Edition</schemaversion>
<lom><general><title><string>Fallback</string></title><description><string>Lab</string></description>
<language>zh-TW</language></general></lom></metadata>
<organizations default="chosen">
<organization identifier="first"><title>Not selected</title><item identifierref="other"/></organization>
<organization identifier="chosen"><title>Selected course</title>
 <item><title>Unit</title><item identifierref="R" parameters="?track=2">
   <adlcp:dataFromLMS>unit 1</adlcp:dataFromLMS>
   <adlcp:completionThreshold minProgressMeasure="0.6"/>
   <adlcp:timeLimitAction>exit,message</adlcp:timeLimitAction>
   <imsss:sequencing><imsss:limitConditions attemptAbsoluteDurationLimit="PT20M"/>
   <imsss:objectives><imsss:primaryObjective><imsss:minNormalizedMeasure>0.75</imsss:minNormalizedMeasure>
   </imsss:primaryObjective></imsss:objectives></imsss:sequencing>
 </item></item></organization>
</organizations>
<resources xml:base="media/"><resource identifier="R" xml:base="files/" adlcp:scormType="sco"
 href="lesson%201.html?lang=en#intro"/></resources></manifest>"""
PATH = 'lesson/media/files/lesson 1.html'


class RuntimeTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user('instructor', role='admin')
        self.learner = User.objects.create_user('student')
        self.course = Course.objects.create(title='Practice', owner=self.owner, published=True)
        self.client = APIClient()
        self.client.force_login(self.owner)

    def launch(self, package):
        launched = self.client.post(f'/api/scorm/{package.pk}/launch/', {}, format='json')
        self.assertEqual(launched.status_code, 200)
        ticket = parse_qs(urlsplit(launched.data['url']).query)['ticket'][0]
        with override_settings(ROOT_URLCONF='config.content_urls'):
            response = APIClient().get('/launch', {'ticket': ticket})
        self.assertEqual(response.status_code, 200)
        return json.loads(response.content.decode().split('const CONFIG=', 1)[1].split(';\n', 1)[0])

    def test_selected_organization_launch_context_and_scoped_files(self):
        with TemporaryDirectory() as directory, override_settings(MEDIA_ROOT=Path(directory)):
            result = self.client.post(f'/api/courses/{self.course.pk}/upload/',
                                      {'file': bundle(MANIFEST, PATH)}, format='multipart')
            self.assertEqual(result.status_code, 201)
            package = ScormPackage.objects.get()
            self.assertEqual(package.title, 'Selected course')
            self.assertEqual(package.launch_path, 'lesson/media/files/lesson%201.html?lang=en&track=2#intro')
            self.assertEqual(package.manifest['description'], 'Lab')
            self.assertEqual(package.manifest['language'], 'zh-TW')
            cmi = self.launch(package)['cmi']
            self.assertEqual(cmi['cmi.launch_data'], 'unit 1')
            self.assertEqual(cmi['cmi.completion_threshold'], '0.6')
            self.assertEqual(cmi['cmi.scaled_passing_score'], '0.75')
            self.assertEqual(cmi['cmi.max_time_allowed'], 'PT20M')
            self.assertEqual(cmi['cmi.time_limit_action'], 'exit,message')

    def test_reject_unsafe_base_missing_default_and_wrong_sco(self):
        for xml in [MANIFEST.replace('lesson/', '../lesson/'), MANIFEST.replace('files/', '//example.test/'),
                    MANIFEST.replace('media/', 'http://example.test/'), MANIFEST.replace('chosen"', 'absent"', 1),
                    MANIFEST.replace('identifierref="R"', 'identifierref="missing"')]:
            with self.subTest(xml=xml), self.assertRaises(ValidationError):
                inspect_package(bundle(xml, PATH, 'lesson 1.html'))

    def test_version12_item_parameters_and_mastery(self):
        xml = """<manifest><organizations><organization><item identifierref="r" parameters="x=2">
        <datafromlms>course</datafromlms><masteryscore>85</masteryscore>
        <maxtimeallowed>0000:25:00</maxtimeallowed><timelimitaction>continue,no message</timelimitaction>
        </item></organization></organizations>
        <resources><resource identifier="r" scormtype="SCO" href="start.html"/></resources></manifest>"""
        with TemporaryDirectory() as directory, override_settings(MEDIA_ROOT=Path(directory)):
            result = self.client.post(f'/api/courses/{self.course.pk}/upload/',
                                      {'file': bundle(xml, 'start.html')}, format='multipart')
            self.assertEqual(result.status_code, 201)
            package = ScormPackage.objects.get()
            self.assertEqual(package.launch_path, 'start.html?x=2')
            cmi = self.launch(package)['cmi']
            self.assertEqual(cmi['cmi.launch_data'], 'course')
            self.assertEqual(cmi['cmi.student_data.mastery_score'], '85')
            self.assertEqual(cmi['cmi.student_data.max_time_allowed'], '0000:25:00')

    def commit(self, package, config, cmi, sequence=None):
        payload = {'nonce': config['nonce'], 'cmi': cmi}
        if sequence is not None:
            payload['sequence'] = sequence
        return self.client.post(f'/api/scorm/{package.pk}/commit/', payload, format='json')

    def test_replacement_retires_launch_commit_and_content_without_erasing_evidence(self):
        with TemporaryDirectory() as directory, override_settings(MEDIA_ROOT=Path(directory)):
            def publish():
                self.client.force_login(self.owner)
                result = self.client.post(f'/api/courses/{self.course.pk}/upload/',
                                          {'file': bundle(MANIFEST, PATH)}, format='multipart')
                self.assertEqual(result.status_code, 201)
                return ScormPackage.objects.get(pk=result.data['id'])

            old = publish()
            self.assertTrue(self.commit(old, self.launch(old), {'cmi.progress_measure': '1'}).data['completed'])
            earned = Enrollment.objects.get(user=self.owner).completed_at
            self.client.force_login(self.learner)
            launch = self.client.post(f'/api/scorm/{old.pk}/launch/', {}, format='json').data
            ticket = parse_qs(urlsplit(launch['url']).query)['ticket'][0]
            content = APIClient()
            with override_settings(ROOT_URLCONF='config.content_urls'):
                self.assertEqual(content.get('/launch', {'ticket': ticket}).status_code, 200)
                asset = f'/packages/{old.pk}/{PATH}'
                self.assertEqual(content.get(asset).status_code, 200)
            self.assertEqual(self.commit(old, launch, {'cmi.location': 'unit-3'}, 1).status_code, 200)
            learner = self.client
            self.client = APIClient()
            new = publish()
            self.client = learner
            stale = self.commit(old, launch, {'cmi.progress_measure': '1'}, 2)
            self.assertEqual(stale.status_code, 409)
            self.assertEqual(stale.data['code'], 'scorm_superseded')
            retry = self.client.post(f'/api/scorm/{old.pk}/launch/', {}, format='json')
            self.assertEqual(retry.status_code, 409)
            self.assertEqual(retry.data['code'], 'scorm_superseded')
            with override_settings(ROOT_URLCONF='config.content_urls'):
                self.assertEqual(content.get('/launch', {'ticket': ticket}).status_code, 403)
                self.assertEqual(content.get(asset).status_code, 403)
            self.assertEqual(ScormSession.objects.get(user=self.learner).sequence, 1)
            self.assertEqual(ScormState.objects.get(user=self.learner).cmi['cmi.location'], 'unit-3')
            self.assertIsNone(Enrollment.objects.get(user=self.learner).completed_at)
            self.assertIsNotNone(earned)
            self.assertEqual(Enrollment.objects.get(user=self.owner).completed_at, earned)
            current = self.launch(new)
            self.assertNotIn('cmi.location', current['cmi'])
            self.assertTrue(self.commit(new, current, {'cmi.progress_measure': '1'}).data['completed'])
            self.assertIsNotNone(Enrollment.objects.get(user=self.learner).completed_at)

    def test_sessions_and_total_time_are_idempotent_and_scoped_by_learner(self):
        package = ScormPackage.objects.create(course=self.course, version='2004', launch_path='index.html')
        self.client.force_login(self.learner)
        first = self.launch(package)
        self.assertEqual(first['cmi']['cmi.entry'], 'ab-initio')
        values = {'cmi.session_time': 'PT1M2.34S', 'cmi.total_time': 'PT9H', 'cmi.exit': 'suspend',
                  'cmi.learner_preference.language': 'es', 'cmi.location': 'unit-2'}
        self.assertEqual(self.commit(package, first, values, 1).status_code, 200)
        self.assertEqual(self.commit(package, first, values, 2).status_code, 200)
        self.assertEqual(self.commit(package, first, {'cmi.session_time': 'PT1S'}, 1).status_code, 409)
        repeated = self.commit(package, first, {'cmi.completion_status': 'completed'}, 2)
        self.assertFalse(repeated.data['completed'])
        next_launch = self.launch(package)
        second = next_launch['cmi']
        self.assertEqual(second['cmi.total_time'], 'PT1M2.34S')
        self.assertEqual(second['cmi.entry'], 'resume')
        self.assertEqual(second['cmi.location'], 'unit-2')
        self.assertNotIn('cmi.exit', second)
        self.assertNotIn('cmi.session_time', second)
        self.assertEqual(second['cmi.learner_preference.language'], 'es')
        self.assertEqual(self.commit(package, first, values).status_code, 403)
        self.assertEqual(self.commit(package, next_launch, {'cmi.session_time': 'PT1S', 'cmi.exit': 'normal'}).status_code, 200)
        third = self.launch(package)['cmi']
        self.assertEqual(third['cmi.entry'], '')
        self.assertEqual(third['cmi.total_time'], 'PT1M3.34S')
        self.client.force_login(self.owner)
        self.assertEqual(self.launch(package)['cmi']['cmi.total_time'], 'PT0S')

    def test_legacy_clock_and_rejected_invalid_session_duration(self):
        package = ScormPackage.objects.create(course=self.course, version='1.2', launch_path='index.html')
        initial = self.launch(package)
        self.assertEqual(self.commit(package, initial, {'cmi.core.session_time': '0000:00:75'}).status_code, 400)
        data = {'cmi.core.session_time': '0001:59:59.5', 'cmi.core.exit': 'suspend'}
        self.assertEqual(self.commit(package, initial, data).status_code, 200)
        second = self.launch(package)
        self.assertEqual(second['cmi']['cmi.core.total_time'], '0001:59:59.50')
        self.assertEqual(second['cmi']['cmi.core.entry'], 'resume')
        self.assertEqual(self.commit(package, second, {'cmi.core.session_time': '0000:00:00.50'}).status_code, 200)
        third = self.launch(package)
        self.assertEqual(third['cmi']['cmi.core.total_time'], '0002:00:00.00')

    def test_single_sco_preserves_the_latest_device_bookmark_and_duration(self):
        package = ScormPackage.objects.create(course=self.course, version='2004', launch_path='index.html')
        self.client.force_login(self.learner)
        first = self.client.post(f'/api/scorm/{package.pk}/launch/', {}, format='json').data
        ticket = parse_qs(urlsplit(first['url']).query)['ticket'][0]
        partial = {'cmi.location': 'part-2', 'cmi.session_time': 'PT8S', 'cmi.exit': 'suspend'}
        self.assertEqual(self.commit(package, first, partial, 1).status_code, 200)
        old = self.client
        self.client = APIClient()
        self.client.force_login(self.learner)
        second = self.launch(package)
        self.assertEqual(second['cmi']['cmi.location'], 'part-2')
        current = {**partial, 'cmi.location': 'part-4', 'cmi.session_time': 'PT15S'}
        self.assertEqual(self.commit(package, second, current, 1).status_code, 200)
        delayed = old.post(f'/api/scorm/{package.pk}/commit/', {
            'nonce': first['nonce'], 'sequence': 2,
            'cmi': {**partial, 'cmi.completion_status': 'completed', 'cmi.session_time': 'PT50S'},
        }, format='json')
        self.assertEqual(delayed.status_code, 409)
        self.assertEqual(delayed.data['code'], 'scorm_superseded')
        with override_settings(ROOT_URLCONF='config.content_urls'):
            self.assertEqual(APIClient().get('/launch', {'ticket': ticket}).status_code, 403)
        self.assertIsNone(Enrollment.objects.get().completed_at)
        self.assertEqual(ScormSession.objects.earliest('pk').sequence, 1)
        self.assertEqual(ScormState.objects.get().cmi['cmi.location'], 'part-4')
        # A different learner's newer launch must not displace this learner.
        old.force_login(self.owner)
        self.assertEqual(old.post(f'/api/scorm/{package.pk}/launch/', {}, format='json').status_code, 200)
        self.assertEqual(self.commit(package, second, current, 2).status_code, 200)
        resumed = self.launch(package)['cmi']
        self.assertEqual(resumed['cmi.location'], 'part-4')
        self.assertEqual(resumed['cmi.total_time'], 'PT23S')

    def test_single_sco_completion_uses_the_declared_edition_without_a_manifest_threshold(self):
        legacy, modern = 'cmi.core.lesson_status', 'cmi.completion_status'
        for version, primary, foreign in [('2004', modern, legacy), ('1.2', legacy, modern)]:
            with self.subTest(version=version):
                course = Course.objects.create(title=version, owner=self.owner, published=True)
                package = ScormPackage.objects.create(course=course, version=version, launch_path='index.html')
                initial = self.launch(package)
                for cmi in [{foreign: 'completed'}, {primary: 'incomplete', foreign: 'completed'}]:
                    self.assertFalse(self.commit(package, initial, cmi).data['completed'])
                    self.assertNotIn(foreign, ScormSession.objects.get(package=package).results)
                    self.assertNotIn(foreign, ScormState.objects.get(package=package).cmi)
                    self.assertIsNone(Enrollment.objects.get(course=course).completed_at)
                self.assertTrue(self.commit(package, initial, {primary: 'completed', foreign: 'incomplete'}).data['completed'])

    def test_nonce_only_session_upgrades_once_but_cannot_supersede_a_newer_launch(self):
        package = ScormPackage.objects.create(course=self.course, version='1.2', launch_path='index.html')
        Enrollment.objects.create(course=self.course, user=self.learner)
        other = APIClient()
        for client in [self.client, other]:
            client.force_login(self.learner)
            legacy = client.session
            legacy['scorm_launches'] = {str(package.pk): 'legacy'}
            legacy.save()
        original = {'nonce': 'legacy'}
        self.assertEqual(self.commit(package, original, {'cmi.core.lesson_location': 'lab'}).status_code, 200)
        self.assertEqual(self.commit(package, original, {'cmi.core.lesson_location': 'inspection'}).status_code, 200)
        self.assertEqual(ScormSession.objects.count(), 1)
        late = other.post(f'/api/scorm/{package.pk}/commit/', {
            **original, 'cmi': {'cmi.core.lesson_status': 'passed'},
        }, format='json')
        self.assertEqual(late.status_code, 409)
        self.assertEqual(late.data['code'], 'scorm_superseded')
        self.assertEqual(ScormSession.objects.count(), 1)
        self.assertIsNone(Enrollment.objects.get().completed_at)
        self.assertEqual(self.launch(package)['cmi']['cmi.core.lesson_location'], 'inspection')

    def test_equal_upload_times_use_the_grade_reports_package_order(self):
        versions = [ScormPackage.objects.create(course=self.course, version='2004', launch_path='index.html')
                    for _ in range(2)]
        older, current = sorted(versions, key=lambda package: package.pk)
        ScormPackage.objects.update(created_at=timezone.now())
        self.assertEqual(self.client.post(f'/api/scorm/{older.pk}/launch/', {}, format='json').status_code, 409)
        self.assertEqual(self.launch(current)['version'], '2004')

    def test_paginated_reports_resolve_activity_titles_per_package_in_one_manifest_lookup(self):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext
        self.client.force_login(self.owner)
        packages = [
            ScormPackage.objects.create(course=self.course, title=name, version='2004', launch_path='a.html',
                                        manifest={'activities': [{'id': 'one', 'title': name + ' start'}]})
            for name in ['Original', 'Revised']
        ]
        ScormSession.objects.bulk_create([
            ScormSession(package=packages[i % 2], user=self.learner, activity='one') for i in range(22)
        ])
        url = f'/api/courses/{self.course.pk}/scorm-sessions/'
        with CaptureQueriesContext(connection) as captured:
            data = self.client.get(url).data
        self.assertEqual([row['activity'] for row in data['items']], ['Revised start', 'Original start'] * 10)
        reads = [row['sql'] for row in captured if '"manifest"' in row['sql']]
        self.assertEqual(len(reads), 1)
        self.assertNotIn('training_scormsession', reads[0])
        next_page = self.client.get(url, {'before': data['next']}).data
        self.assertEqual([row['activity'] for row in next_page['items']], ['Revised start', 'Original start'])
        self.assertIsNone(next_page['next'])

    def test_reviewer_can_leave_feedback_learner_sees_only_own_result(self):
        package = ScormPackage.objects.create(course=self.course, version='2004', launch_path='index.html')
        self.client.force_login(self.learner)
        initial = self.launch(package)
        data = {'cmi.interactions.0.id': 'answer-1', 'cmi.interactions.0.result': 'correct',
                'cmi.interactions.0.learner_response': 'true', 'cmi.suspend_data': 'private data',
                'cmi.interactions.0.correct_responses.0.pattern': 'answer key',
                'cmi.comments_from_learner.0.comment': 'I need help',
                'cmi.comments_from_lms.0.comment': 'forged', 'cmi.session_time': 'PT5S', 'cmi.score.scaled': '0.8'}
        self.assertEqual(self.commit(package, initial, data).status_code, 200)
        url = f'/api/courses/{self.course.pk}/scorm-sessions/'
        self.assertEqual(self.client.get(url).status_code, 403)
        own = self.client.get(url, {'mine': '1'})
        self.assertEqual(own.status_code, 200)
        self.assertNotIn(b'private data', own.content)
        self.assertNotIn(b'answer key', own.content)
        self.assertNotIn(b'forged', own.content)
        row = own.data['items'][0]
        self.assertEqual(row['centiseconds'], 500)
        self.assertEqual(row['comments'], ['I need help'])
        self.assertEqual(row['score'], '0.8')
        self.assertEqual(row['interactions'][0]['response'], 'true')
        payload = {'session': row['id'], 'feedback': 'Review unit 2'}
        self.assertEqual(self.client.post(url, payload, format='json').status_code, 403)
        self.client.force_login(self.owner)
        self.launch(package)
        self.assertEqual(len(self.client.get(url).data['items']), 2)
        self.assertEqual(self.client.get(url, {'before': 'invalid'}).status_code, 400)
        self.assertEqual(len(self.client.get(url, {'mine': '1'}).data['items']), 1)
        self.assertEqual(self.client.post(url, payload, format='json').status_code, 200)
        other = Course.objects.create(title='Other', owner=self.owner)
        self.assertEqual(self.client.post(f'/api/courses/{other.pk}/scorm-sessions/', payload, format='json').status_code, 404)
        self.client.force_login(self.learner)
        self.assertEqual(self.launch(package)['cmi']['cmi.comments_from_lms.0.comment'], 'Review unit 2')
        self.assertEqual(len(self.client.get(url, {'mine': '1'}).data['items']), 2)
        creator = User.objects.create_user('creator', role='course_creator')
        self.course.owner = creator
        self.course.save()
        self.client.force_login(creator)
        self.assertEqual(self.client.get(url).status_code, 403)
        self.assertEqual(self.client.post(url, payload, format='json').status_code, 403)

    def test_manifest_thresholds_override_client_claims_without_conflating_completion_and_success(self):
        policy = {'cmi.completion_threshold': '0.60', 'cmi.scaled_passing_score': '0.75'}
        package = ScormPackage.objects.create(
            course=self.course, version='2004', launch_path='index.html', manifest={'launch': policy},
        )
        config = self.launch(package)
        claims = {
            'cmi.completion_threshold': '0', 'cmi.scaled_passing_score': '0', 'cmi.core.lesson_status': 'passed',
            'cmi.progress_measure': '0.599', 'cmi.score.scaled': '.75', 'cmi.completion_status': 'completed',
            'cmi.success_status': 'failed',
        }
        for key, value in [('cmi.progress_measure', 'NaN'), ('cmi.score.scaled', '1.1')]:
            self.assertEqual(self.commit(package, config, {**claims, key: value}).status_code, 400)
        first = self.commit(package, config, claims)
        self.assertEqual(first.status_code, 200)
        self.assertFalse(first.data['completed'])
        row = ScormSession.objects.get()
        self.assertEqual(row.results['cmi.completion_status'], 'incomplete')
        self.assertEqual(row.results['cmi.success_status'], 'passed')
        second = self.commit(package, config, {**claims, 'cmi.progress_measure': '.60', 'cmi.score.scaled': '0.74'})
        self.assertTrue(second.data['completed'])
        saved = self.launch(package)['cmi']
        self.assertEqual(saved['cmi.completion_status'], 'completed')
        self.assertEqual(saved['cmi.success_status'], 'failed')

    def test_mastery_policy_uses_raw_score_and_does_not_accept_forged_threshold(self):
        package = ScormPackage.objects.create(
            course=self.course, version='1.2', launch_path='index.html',
            manifest={'launch': {'cmi.student_data.mastery_score': '85'}},
        )
        config = self.launch(package)
        payload = {'cmi.core.score.raw': '84.9', 'cmi.student_data.mastery_score': '1',
                   'cmi.core.lesson_status': 'passed', 'cmi.completion_status': 'completed'}
        self.assertFalse(self.commit(package, config, payload).data['completed'])
        self.assertEqual(ScormSession.objects.get().results['cmi.core.lesson_status'], 'failed')
        self.assertTrue(self.commit(package, config, {'cmi.core.score.raw': '85'}).data['completed'])
        self.assertEqual(self.launch(package)['cmi']['cmi.core.lesson_status'], 'passed')

    def test_manifest_disabled_targets_and_invalid_decimal(self):
        xml = MANIFEST.replace('minProgressMeasure=', 'completedByMeasure="false" minProgressMeasure=')
        xml = xml.replace('<imsss:primaryObjective>', '<imsss:primaryObjective satisfiedByMeasure="false">')
        manifest = {}
        archive, *_ = inspect_package(bundle(xml, PATH), manifest=manifest)
        archive.close()
        self.assertNotIn('cmi.completion_threshold', manifest['launch'])
        self.assertNotIn('cmi.scaled_passing_score', manifest['launch'])
        for value in ('NaN', '0.6e0', '1.01', '-1'):
            with self.subTest(value=value), self.assertRaises(ValidationError):
                inspect_package(bundle(MANIFEST.replace('0.6', value), PATH))

    def test_relaunch_before_initial_save_and_after_autosave_preserves_elapsed_time(self):
        package = ScormPackage.objects.create(
            course=self.course, version='2004', launch_path='index.html',
            manifest={'launch': {'cmi.max_time_allowed': 'PT2M'}},
        )
        self.launch(package)
        ScormSession.objects.update(started_at=timezone.now() - timedelta(seconds=20))
        second = self.launch(package)
        self.assertLessEqual(second['time_limit_ms'], 100000)
        self.assertGreater(second['time_limit_ms'], 98000)
        response = self.client.post(f'/api/scorm/{package.pk}/commit/', {
            'nonce': second['nonce'], 'terminated': False, 'cmi': {'cmi.session_time': 'PT10S'},
        }, format='json')
        self.assertEqual(response.status_code, 200)
        third = self.launch(package)
        self.assertEqual(third['time_limit_ms'], second['time_limit_ms'] - 10000)
        # A dropped frame is still using time even after its last autosave.
        self.client.post(f'/api/scorm/{package.pk}/commit/', {
            'nonce': third['nonce'], 'terminated': False, 'cmi': {},
        }, format='json')
        current = ScormSession.objects.latest('pk')
        current.started_at = timezone.now() - timedelta(minutes=2)
        current.save(update_fields=['started_at'])
        self.assertEqual(self.launch(package)['time_limit_ms'], 0)

    def test_time_budget_per_attempt_carries_across_suspends_only(self):
        package = ScormPackage.objects.create(
            course=self.course, version='2004', launch_path='index.html',
            manifest={'launch': {'cmi.max_time_allowed': 'PT2M', 'cmi.time_limit_action': 'exit,message'}},
        )
        first = self.launch(package)
        self.assertEqual(first['time_limit_ms'], 120000)
        entry = {'cmi.exit': 'suspend', 'cmi.session_time': 'PT30S'}
        self.assertEqual(self.commit(package, first, entry).status_code, 200)
        second = self.launch(package)
        self.assertEqual(second['time_limit_ms'], 90000)
        self.assertEqual(self.commit(package, second, entry).status_code, 200)
        self.assertEqual(self.commit(package, second, entry).status_code, 200)
        third = self.launch(package)
        self.assertEqual(third['time_limit_ms'], 60000)
        self.assertEqual(self.commit(package, third, {'cmi.exit': 'time-out'}).status_code, 200)
        self.assertEqual(self.launch(package)['time_limit_ms'], 120000)
        self.client.force_login(self.learner)
        self.assertEqual(self.launch(package)['time_limit_ms'], 120000)

    def test_validate_limit_and_action_in_manifest_before_launch(self):
        for source, target in [('PT20M', 'not-a-duration'), ('exit,message', 'unknown')]:
            with self.subTest(target=target), self.assertRaises(ValidationError):
                inspect_package(bundle(MANIFEST.replace(source, target), PATH))

    def test_measure_flags_supply_default_targets_when_thresholds_are_omitted(self):
        xml = MANIFEST.replace('minProgressMeasure="0.6"', 'completedByMeasure="true"')
        xml = xml.replace('<imsss:primaryObjective><imsss:minNormalizedMeasure>0.75</imsss:minNormalizedMeasure>',
                          '<imsss:primaryObjective satisfiedByMeasure="1">')
        manifest = {}
        archive, *_ = inspect_package(bundle(xml, PATH), manifest=manifest)
        archive.close()
        self.assertEqual(manifest['launch']['cmi.completion_threshold'], '1.0')
        self.assertEqual(manifest['launch']['cmi.scaled_passing_score'], '1.0')
        with self.assertRaises(ValidationError):
            inspect_package(bundle(xml.replace('completedByMeasure="true"', 'completedByMeasure="maybe"'), PATH))

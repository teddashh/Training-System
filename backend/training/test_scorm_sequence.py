"""Structured multi-SCO packages, item-scoped state and learner navigation."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import parse_qs, urlsplit

from django.test import TestCase, override_settings
from rest_framework.exceptions import ValidationError
from rest_framework.test import APIClient

from .models import Course, ScormPackage, ScormSession, ScormState, User
from .scorm import inspect_package
from .scorm_tracking import launch_context, save_session, time_budget
from .test_scorm_contract import bundle


class ActivityStateTests(TestCase):
    def test_activity_stores_identical_learner_and_package_without_sharing_state(self):
        learner = User.objects.create_user('operator')
        course = Course.objects.create(owner=learner, title='Packaging', published=True)
        package = ScormPackage.objects.create(course=course, version='2004', launch_path='index.html')
        for name, elapsed in [('intro', 20), ('lab', 40)]:
            session = ScormSession.objects.create(package=package, user=learner, activity=name)
            save_session(session, {'cmi.location': name, 'cmi.exit': 'suspend', 'cmi.session_time': f'PT{elapsed}S',
                                   'cmi.completion_status': 'completed', 'cmi.success_status': 'passed'}, 1, {})
        self.assertEqual(ScormState.objects.count(), 2)
        ScormState.objects.filter(activity='intro').update(feedback='Review the diagram')
        intro = launch_context(package, learner, 'en', activity='intro')
        lab = launch_context(package, learner, 'en', activity='lab')
        self.assertEqual(intro['cmi.comments_from_lms'], 'Review the diagram')
        self.assertEqual(lab['cmi.comments_from_lms'], '')
        self.assertEqual(lab['cmi.location'], 'lab')
        self.assertEqual(intro['cmi.total_time'], 'PT20S')
        self.assertEqual(lab['cmi.total_time'], 'PT40S')
        self.assertEqual(launch_context(package, learner, 'en')['cmi.total_time'], 'PT0S')
        policy = {'cmi.max_time_allowed': 'PT60S'}
        self.assertEqual(time_budget(package, learner, activity='lab', policy=policy), (20000, 4000))
        self.assertEqual(time_budget(package, learner, activity='intro', policy=policy), (40000, 2000))
        save_session(session, {'cmi.progress_measure': '.1', 'cmi.success_status': 'failed'}, 2, {})
        state = ScormState.objects.get(activity='lab')
        self.assertEqual(state.progress, 100)
        self.assertTrue(state.satisfied)


MULTI = """<manifest xmlns:adlcp="urn:adl" xmlns:imsss="urn:seq">
<metadata><schemaversion>2004 4th Edition</schemaversion></metadata>
<organizations default="training">
 <organization identifier="other"><item identifier="ignore" identifierref="r1"/></organization>
 <organization identifier="training">
  <title>Operations</title>
  <item identifier="group"><title>Checks</title>
   <item identifier="intro" identifierref="r1"><title>Overview</title>
    <adlcp:dataFromLMS>one</adlcp:dataFromLMS>
    <imsss:sequencing><imsss:objectives>
     <imsss:primaryObjective objectiveID="goal" satisfiedByMeasure="true">
      <imsss:minNormalizedMeasure>0.8</imsss:minNormalizedMeasure>
      <imsss:mapInfo targetObjectiveID="global-intro" writeSatisfiedStatus="true"/>
     </imsss:primaryObjective>
    </imsss:objectives></imsss:sequencing>
   </item>
   <item identifier="lab" identifierref="r2" parameters="?mode=lab"><title>Practice</title>
    <adlcp:dataFromLMS>two</adlcp:dataFromLMS>
    <imsss:sequencing>
     <imsss:sequencingRules>
      <imsss:preConditionRule>
       <imsss:ruleConditions><imsss:ruleCondition referencedObjective="pre" operator="not"
         condition="satisfied"/></imsss:ruleConditions>
       <imsss:ruleAction action="disabled"/>
      </imsss:preConditionRule>
     </imsss:sequencingRules>
     <imsss:objectives><imsss:objective objectiveID="pre">
      <imsss:mapInfo targetObjectiveID="global-intro" readSatisfiedStatus="true"/>
     </imsss:objective></imsss:objectives>
    </imsss:sequencing>
   </item>
   <imsss:sequencing><imsss:controlMode choice="false" flow="true"/></imsss:sequencing>
  </item>
 </organization>
</organizations>
<resources xml:base="unit/">
 <resource identifier="r2" adlcp:scormType="sco" href="lab.html"/>
 <resource identifier="r1" adlcp:scormType="sco" href="intro.html"/>
</resources></manifest>"""

LEGACY = """<manifest><organizations><organization identifier="course">
 <item identifier="one" identifierref="a"/>
 <item identifier="two" identifierref="b"/>
 <item identifier="three" identifierref="a" parameters="p=3">
  <prerequisites type="aicc_script">one &amp; two</prerequisites>
 </item>
</organization></organizations><resources>
 <resource identifier="a" scormtype="sco" href="intro.html"/>
 <resource identifier="b" scormtype="sco" href="lab.html"/>
</resources></manifest>"""


class ManifestTests(TestCase):
    def test_selected_organization_controls_order_and_resolves_satisfaction(self):
        manifest = {}
        archive, version, path, title = inspect_package(bundle(MULTI, 'unit/intro.html', 'unit/lab.html'), manifest=manifest)
        archive.close()
        self.assertEqual((version, path, title), ('2004', 'unit/intro.html', 'Operations'))
        intro, lab = manifest['activities']
        self.assertEqual([intro['id'], lab['id']], ['intro', 'lab'])
        self.assertEqual(lab['trail'], ['Checks'])
        self.assertEqual(lab['path'], 'unit/lab.html?mode=lab')
        self.assertEqual(lab['requires_pass'], ['intro'])
        self.assertFalse(lab['choice'])
        self.assertEqual(intro['launch']['cmi.scaled_passing_score'], '0.8')
        self.assertEqual(lab['launch'], {'cmi.launch_data': 'two'})

    def test_legacy_supporting_asset_does_not_convert_a_single_sco_to_a_sequence(self):
        xml = """<manifest><organizations><organization>
        <item identifierref="file"/><item identifierref="lesson"/>
        </organization></organizations><resources>
        <resource identifier="file" scormtype="asset" href="manual.html"/>
        <resource identifier="lesson" scormtype="sco" href="main.html"/>
        </resources></manifest>"""
        manifest = {}
        archive, _, path, _ = inspect_package(bundle(xml, 'manual.html', 'main.html'), manifest=manifest)
        archive.close()
        self.assertEqual(path, 'main.html')
        self.assertNotIn('activities', manifest)

    def test_legacy_prerequisites_and_distinct_references_to_one_sco(self):
        manifest = {}
        archive, *_ = inspect_package(bundle(LEGACY, 'intro.html', 'lab.html'), manifest=manifest)
        archive.close()
        one, two, three = manifest['activities']
        self.assertEqual(three['requires_completion'], ['one', 'two'])
        self.assertEqual(three['path'], 'intro.html?p=3')
        self.assertEqual(one['path'], 'intro.html')
        self.assertTrue(two['choice'])

    def test_reject_unordered_duplicate_external_unknown_and_unsupported_rule_inputs(self):
        for before, after in [('identifier="lab"', 'identifier="intro"'),
                              ('identifier="r2"', 'identifier="r1"'), ('identifierref="r2"', 'identifierref="missing"'),
                              ('href="lab.html"', 'href="https://example.org/lab.html"'),
                              ('href="lab.html"', 'href="%2e%2e/lab.html"'),
                              ('"pre" operator="not"', '"absent" operator="not"'),
                              ('action="disabled"', 'action="skip"'),
                              ('<imsss:ruleAction', '<imsss:ruleAction action="disabled"/><imsss:ruleAction'),
                              ('<imsss:sequencingRules>', '<imsss:sequencingRules/><imsss:sequencingRules>'),
                              ('choice="false" flow="true"', 'choice="false" flow="false"'),
                              ('<imsss:sequencingRules>', '<imsss:rollupRules/><imsss:sequencingRules>'),
                              ('<organizations default="training">', '<organizations>')]:
            with self.subTest(before=before), self.assertRaises(ValidationError):
                inspect_package(bundle(MULTI.replace(before, after), 'unit/intro.html', 'unit/lab.html'))
        for condition in ('one &amp; three', 'missing', 'one | two'):
            with self.subTest(condition=condition), self.assertRaises(ValidationError):
                inspect_package(bundle(LEGACY.replace('one &amp; two', condition), 'intro.html', 'lab.html'))


class SequenceTests(TestCase):
    def setUp(self):
        media = TemporaryDirectory()
        self.addCleanup(media.cleanup)
        self.enterContext(override_settings(MEDIA_ROOT=Path(media.name)))
        self.owner = User.objects.create_user('instructor', role='admin')
        self.learner = User.objects.create_user('learner')
        self.course = Course.objects.create(owner=self.owner, title='Site checks', published=True)
        self.client = APIClient()
        self.content = APIClient()

    def upload(self, xml, *paths):
        self.client.force_login(self.owner)
        response = self.client.post(f'/api/courses/{self.course.pk}/upload/', {'file': bundle(xml, *paths)},
                                    format='multipart')
        self.assertEqual(response.status_code, 201, response.data)
        self.package = ScormPackage.objects.get()
        self.base = f'/api/scorm/{self.package.pk}/'
        self.client.force_login(self.learner)

    def start(self, **params):
        response = self.client.post(self.base + 'launch/', params, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        ticket = parse_qs(urlsplit(response.data['url']).query)['ticket'][0]
        with override_settings(ROOT_URLCONF='config.content_urls'):
            page = self.content.get('/launch', {'ticket': ticket})
        self.assertEqual(page.status_code, 200)
        self.config = json.loads(page.content.decode().split('const CONFIG=', 1)[1].split(';\n', 1)[0])
        self.nonce = response.data['nonce']
        return response.data['navigation']

    def denied(self, activity, navigation='choice'):
        response = self.client.post(self.base + 'launch/', {
            'nonce': self.nonce, 'activity': activity, 'navigation': navigation,
        }, format='json')
        self.assertEqual(response.status_code, 403)

    def save(self, cmi):
        response = self.client.post(self.base + 'commit/', {'nonce': self.nonce, 'cmi': cmi}, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        return response.data

    def test_hierarchy_objective_barrier_navigation_and_feedback(self):
        self.upload(MULTI, 'unit/intro.html', 'unit/lab.html', 'shared.png')
        nav = self.start()
        self.assertEqual(nav['current'], 'intro')
        self.assertIsNone(nav['next'])
        self.assertEqual(nav['items'][0]['trail'], ['Checks'])
        self.assertTrue(self.config['src'].endswith('/unit/intro.html'))
        self.assertEqual(self.config['cmi']['cmi.launch_data'], 'one')
        with override_settings(ROOT_URLCONF='config.content_urls'):
            base = f'/packages/{self.package.pk}/'
            self.assertEqual(self.content.get(base + 'unit/lab.html').status_code, 403)
            self.assertEqual(self.content.get(base + 'shared.png').status_code, 200)
        self.denied('lab')
        self.denied('lab', 'continue')
        self.denied('ignore')
        self.assertEqual(self.save({'cmi.progress_measure': '.50'})['progress'], 25)
        state = {'cmi.completion_status': 'completed', 'cmi.score.scaled': '.7',
                 'cmi.location': 'intro-marker', 'cmi.session_time': 'PT15S'}
        failed = self.save(state)
        self.assertIsNone(failed['navigation']['next'])
        self.assertEqual(failed['progress'], 50)
        self.denied('lab', 'continue')
        passed = self.save({**state, 'cmi.score.scaled': '.9'})
        self.assertEqual(passed['navigation']['next'], 'lab')
        self.denied('lab')  # disabled direct choice, only flow navigation is enabled
        previous = self.nonce
        nav = self.start(nonce=previous, activity='lab', navigation='continue')
        self.assertEqual(nav['current'], 'lab')
        self.assertEqual(nav['previous'], 'intro')
        self.assertTrue(self.config['src'].endswith('/unit/lab.html?mode=lab'))
        self.assertEqual(self.config['cmi']['cmi.launch_data'], 'two')
        self.assertNotIn('cmi.location', self.config['cmi'])
        self.assertEqual(self.config['cmi']['cmi.total_time'], 'PT0S')
        self.assertEqual(self.client.post(self.base + 'commit/', {'nonce': previous, 'cmi': state},
                                          format='json').status_code, 403)
        self.assertEqual(self.save({'cmi.completion_status': 'completed'})['progress'], 100)
        self.start(nonce=self.nonce, navigation='previous', activity='intro')
        self.assertEqual(self.config['cmi']['cmi.location'], 'intro-marker')
        self.assertEqual(self.config['cmi']['cmi.total_time'], 'PT15S')
        url = f'/api/courses/{self.course.pk}/scorm-sessions/'
        self.client.force_login(self.owner)
        intro = ScormSession.objects.get(activity='intro', saved_at__isnull=False)
        self.assertEqual(self.client.post(url, {'session': intro.pk, 'feedback': 'Read the diagram'},
                                          format='json').status_code, 200)
        items = self.client.get(url).data['items']
        self.assertEqual({row['activity'] for row in items}, {'Overview', 'Practice'})
        self.assertFalse(next(row['feedback'] for row in items if row['activity'] == 'Practice'))
        self.client.force_login(self.owner)
        self.assertEqual(self.start()['current'], 'intro')
        self.denied('lab')

    def test_choice_is_scoped_to_eligible_activities_and_default_resumes_unfinished_work(self):
        self.upload(LEGACY, 'intro.html', 'lab.html')
        nav = self.start()
        self.assertEqual([r['available'] for r in nav['items']], [True, True, False])
        self.denied('three')
        self.start(nonce=self.nonce, navigation='choice', activity='two')
        self.assertEqual(self.save({'cmi.core.lesson_status': 'passed'})['progress'], 33)
        self.denied('three')
        self.assertEqual(self.start()['current'], 'one')
        result = self.save({'cmi.core.lesson_status': 'completed'})
        self.assertTrue(result['navigation']['items'][2]['available'])
        self.assertEqual(self.start()['current'], 'three')
        self.assertTrue(self.config['src'].endswith('intro.html?p=3'))
        self.assertEqual(self.config['cmi']['cmi.core.entry'], 'ab-initio')
        self.assertTrue(self.save({'cmi.core.lesson_status': 'passed'})['completed'])

    def test_edition_mismatch_cannot_open_a_gated_item_and_bad_json_is_rejected(self):
        self.upload(MULTI, 'unit/intro.html', 'unit/lab.html')
        self.start()
        for action in ('launch/', 'commit/'):
            self.assertEqual(self.client.post(self.base + action, ['invalid'], format='json').status_code, 400)
        state = {'cmi.core.lesson_status': 'passed', 'cmi.completion_status': 'incomplete',
                 'cmi.success_status': 'failed'}
        result = self.save(state)
        self.assertIsNone(result['navigation']['next'])
        self.assertLess(result['progress'], 50)
        self.denied('lab', 'continue')

    def test_forward_only_flow_never_strands_a_learner_beyond_a_failed_required_objective(self):
        middle = '<item identifier="reading" identifierref="r3"><title>Reading</title></item>'
        xml = MULTI.replace('<item identifier="lab"', middle + '<item identifier="lab"')
        xml = xml.replace('choice="false"', 'choice="false" forwardOnly="true"')
        xml = xml.replace('</resources>', '<resource identifier="r3" scormtype="sco" href="read.html"/></resources>')
        self.upload(xml, 'unit/intro.html', 'unit/read.html', 'unit/lab.html')
        self.start()
        result = self.save({'cmi.completion_status': 'completed', 'cmi.score.scaled': '0.7'})
        self.assertIsNone(result['navigation']['next'])
        self.denied('reading', 'continue')
        self.assertEqual(self.start()['current'], 'intro')
        self.save({'cmi.completion_status': 'completed', 'cmi.score.scaled': '0.8'})
        nav = self.start(nonce=self.nonce, activity='reading', navigation='continue')
        self.assertIsNone(nav['previous'])
        self.denied('intro', 'previous')
        self.save({'cmi.completion_status': 'completed'})
        self.start(nonce=self.nonce, activity='lab', navigation='continue')
        self.assertTrue(self.save({'cmi.completion_status': 'completed'})['completed'])
        self.assertEqual(self.start()['current'], 'intro')

"""Structured multi-SCO packages, item-scoped state and learner navigation."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from django.test import TestCase, override_settings
from rest_framework.exceptions import ValidationError
from rest_framework.test import APIClient

from .models import Course, ScormPackage, ScormSession, ScormState, User
from .scorm import inspect_package
from .scorm_tracking import launch_context, save_session, time_budget
from .test_scorm_contract import bundle


class ActivityStateTests(TestCase):
    def test_new_attempt_is_opt_in_and_keeps_feedback_preferences_time_and_history(self):
        learner = User.objects.create_user('operator')
        course = Course.objects.create(owner=learner, title='Packaging', published=True)
        package = ScormPackage.objects.create(course=course, version='2004', launch_path='index.html')
        session = ScormSession.objects.create(package=package, user=learner)
        policy = {'cmi.launch_data': 'training:retry-on-completion'}
        cmi = {'cmi.suspend_data': 'old', 'cmi.completion_status': 'completed', 'cmi.success_status': 'failed',
               'cmi.score.raw': '50', 'cmi.interactions.4.id': 'fifth', 'cmi.session_time': 'PT15S',
               'cmi.learner_preference.language': 'es', 'cmi.exit': 'normal'}
        save_session(session, cmi, 1, policy)
        ScormState.objects.filter(package=package).update(feedback='Review the counts')
        retry = launch_context(package, learner, 'en', policy=policy)
        self.assertEqual(retry['cmi.entry'], 'ab-initio')
        self.assertEqual(retry['cmi.total_time'], 'PT15S')
        self.assertEqual(retry['cmi.learner_preference.language'], 'es')
        self.assertEqual(retry['cmi.comments_from_lms.0.comment'], 'Review the counts')
        for key in ('cmi.score.raw', 'cmi.success_status', 'cmi.suspend_data', 'cmi.interactions.4.id'):
            self.assertNotIn(key, retry)
        session.refresh_from_db()
        self.assertEqual(session.results['cmi.score.raw'], '50')
        unchanged = launch_context(package, learner, 'en', policy={})
        self.assertEqual(unchanged['cmi.score.raw'], '50')
        save_session(session, {**cmi, 'cmi.exit': 'suspend'}, 2, policy)
        resumed = launch_context(package, learner, 'en', policy=policy)
        self.assertEqual(resumed['cmi.entry'], 'resume')
        self.assertEqual(resumed['cmi.suspend_data'], 'old')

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

    def test_shared_sequencing_rules_merge_with_top_level_inline_overrides(self):
        shared = '<sequencingCollection><sequencing ID="common"><controlMode choice="false"/>' \
                 '<limitConditions attemptAbsoluteDurationLimit="PT6M"/></sequencing></sequencingCollection>'
        inline = '<sequencing IDRef="common"><controlMode choice="true"/></sequencing>'
        xml = sequence_xml(first=inline, second='<sequencing IDRef="common"/>').replace('</manifest>', shared + '</manifest>')
        manifest = {}
        archive, *_ = inspect_package(bundle(xml, *ROUTE_FILES), manifest=manifest)
        archive.close()
        one, two, three = manifest['activities']
        self.assertTrue(one['choice'])
        self.assertFalse(two['choice'])
        self.assertTrue(three['choice'])
        for item in (one, two):
            self.assertEqual(item['launch']['cmi.max_time_allowed'], 'PT6M')
        self.assertNotIn('cmi.max_time_allowed', three['launch'])

    def test_shared_control_flags_are_validated_before_inheritance(self):
        for attr in ['flow="sometimes"', 'forwardOnly="maybe"', 'choice="maybe"', 'choiceExit="neither"',
                     'useCurrentAttemptObjectiveInfo="false"', 'useCurrentAttemptProgressInfo="false"',
                     'forwardonly="true"']:
            definition = f'<sequencing ID="rule"><controlMode {attr}/></sequencing>'
            xml = linear_xml(second='<sequencing IDRef="rule"/>').replace(
                '</manifest>', f'<sequencingCollection>{definition}</sequencingCollection></manifest>')
            with self.subTest(attr=attr), self.assertRaises(ValidationError):
                inspect_package(bundle(xml, *ROUTE_FILES))

    def test_single_sco_cannot_silently_ignore_a_gate_or_duplicate_sequence(self):
        for definition in [
            ('<sequencing><sequencingRules><preConditionRule><ruleConditions>'
            '<ruleCondition condition="always"/></ruleConditions><ruleAction action="disabled"/>'
            '</preConditionRule></sequencingRules></sequencing>'),
            '<sequencing/><sequencing><limitConditions attemptAbsoluteDurationLimit="PT1M"/></sequencing>',
            ('<sequencing><limitConditions attemptAbsoluteDurationLimit="PT2M"/>'
            '<limitConditions attemptAbsoluteDurationLimit="PT3M"/></sequencing>'),
        ]:
            xml = f"""<manifest><metadata><schemaversion>2004</schemaversion></metadata>
                <organizations><organization identifier="course"><item identifier="one" identifierref="ref">
                {definition}</item></organization></organizations>
                <resources><resource identifier="ref" scormtype="sco" href="lesson.html"/></resources></manifest>"""
            with self.subTest(definition=definition), self.assertRaises(ValidationError):
                inspect_package(bundle(xml, 'lesson.html'))

    def test_global_writers_and_local_objectives_must_be_unambiguous(self):
        for old, new in [
            ('writeNormalizedMeasure="true"', 'writeNormalizedMeasure="true" readMeasure="false"'),
            ('<primaryObjective>', '<primaryObjective/><primaryObjective>'),
            ('<objective objectiveID="gate">', '<objective objectiveID="gate"/><objective objectiveID="gate">'),
        ]:
            with self.subTest(new=new), self.assertRaises(ValidationError):
                inspect_package(bundle(measured_xml().replace(old, new), *ROUTE_FILES))

    def test_invalid_sequencing_collection_cannot_silently_remove_attempt_limits(self):
        template = sequence_xml(first='<sequencing IDRef="shared"/>')
        for data in ['', '<sequencing ID="other"/>', '<sequencing ID="shared" IDRef="sub"/>',
                     '<sequencing ID="shared"/><sequencing ID="shared"/>',
                     '<sequencing ID="shared"><controlMode/><controlMode/></sequencing>']:
            bad = '<sequencingCollection>' + data + '</sequencingCollection>'
            with self.subTest(data=data), self.assertRaises(ValidationError):
                inspect_package(bundle(template.replace('</manifest>', bad + '</manifest>'), *ROUTE_FILES))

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

    def test_competing_devices_share_a_bookmark_per_activity(self):
        self.upload(MULTI, 'unit/intro.html', 'unit/lab.html', 'shared.png')
        self.assertFalse(self.package.manifest.get('managed_sequence'))
        self.start()
        older, previous = self.client, self.nonce
        self.client = APIClient()
        self.client.force_login(self.learner)
        self.start()
        fresh = {'cmi.completion_status': 'completed', 'cmi.score.scaled': '.5',
                 'cmi.location': 'current', 'cmi.suspend_data': 'worksheet'}
        self.assertIsNone(self.save(fresh)['navigation']['next'])
        delayed = {**fresh, 'cmi.score.scaled': '.9', 'cmi.location': 'previous'}
        response = older.post(self.base + 'commit/', {'nonce': previous, 'cmi': delayed}, format='json')
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.data['code'], 'scorm_superseded')
        self.denied('lab', 'continue')
        self.assertEqual(ScormState.objects.get(activity='intro').cmi['cmi.location'], 'current')
        self.assertEqual(self.save({**fresh, 'cmi.score.scaled': '.9'})['navigation']['next'], 'lab')
        self.start(nonce=self.nonce, activity='lab', navigation='continue')
        # A fresh launch in the other activity must not displace this lab session.
        ScormSession.objects.create(package=self.package, user=self.learner, activity='intro')
        self.assertEqual(self.save({'cmi.completion_status':'completed'})['progress'], 100)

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

    def test_choice_exit_restricts_only_choices_out_of_the_current_cluster(self):
        controls = '<sequencing><controlMode choiceExit="false"/></sequencing>'
        xml = sequence_xml().replace('<item identifier="intro"', '<item identifier="chapter"><item identifier="intro"')
        xml = xml.replace('<item identifier="end"', controls + '</item><item identifier="end"')
        self.upload(xml, *ROUTE_FILES)
        nav = self.start()
        self.assertEqual([item['available'] for item in nav['items']], [True, True, False])
        self.denied('end')
        self.start(nonce=self.nonce, activity='quiz', navigation='choice')
        nav = self.save(COMPLETE)['navigation']
        self.assertEqual(nav['next'], 'end')
        self.denied('end')
        nav = self.start(nonce=self.nonce, activity='end', navigation='continue')
        self.assertTrue(all(item['available'] for item in nav['items']))

    def test_choice_exit_on_a_leaf_disables_choice_but_preserves_flow(self):
        controls = '<sequencing><controlMode choiceExit="false"/></sequencing>'
        self.upload(sequence_xml(first=controls), *ROUTE_FILES)
        nav = self.start()
        self.assertEqual([item['available'] for item in nav['items']], [True, False, False])
        self.save(COMPLETE)
        self.denied('quiz')
        self.assertEqual(self.start(nonce=self.nonce, activity='quiz', navigation='continue')['current'], 'quiz')
        with self.assertRaises(ValidationError):
            inspect_package(bundle(sequence_xml(first=controls.replace('choiceExit=', 'flow="false" choiceExit=')), *ROUTE_FILES))

    def test_any_satisfied_objective_can_unlock_after_last_alternative(self):
        self.upload(alternative_xml('all'), *ROUTE_FILES)
        self.start()
        nav = self.save({**COMPLETE, 'cmi.success_status': 'failed'})['navigation']
        self.assertEqual(nav['next'], 'quiz')
        self.denied('end')
        self.start(nonce=self.nonce, navigation='continue', activity='quiz')
        self.assertIsNone(self.save({**COMPLETE, 'cmi.success_status': 'failed'})['navigation']['next'])
        self.assertEqual(self.start()['current'], 'quiz')
        self.assertEqual(self.save({**COMPLETE, 'cmi.success_status': 'passed'})['navigation']['next'], 'end')
        self.assertEqual(self.start()['current'], 'end')
        self.assertTrue(self.save(COMPLETE)['completed'])

    def test_bounded_alternative_gate_does_not_strand_a_learner_at_the_first_writer(self):
        self.upload(alternative_xml('all', bounded=True), *ROUTE_FILES)
        self.start()
        self.save({**COMPLETE, 'cmi.success_status': 'passed'})
        self.assertEqual(self.start()['current'], 'quiz')
        self.assertEqual(self.save({**COMPLETE, 'cmi.success_status': 'failed'})['navigation']['next'], 'end')
        self.assertEqual(self.start()['current'], 'end')

    def test_each_unsatisfied_writer_blocks_when_any_condition_disables(self):
        self.upload(alternative_xml('any'), *ROUTE_FILES)
        self.start()
        self.assertIsNone(self.save({**COMPLETE, 'cmi.success_status': 'failed'})['navigation']['next'])
        self.assertEqual(self.start()['current'], 'intro')
        for xml in [alternative_xml('unknown'), alternative_xml('all').replace('operator="not"', 'operator="x"'),
                    alternative_xml('all').replace('condition="satisfied"', 'condition="satisfied" bogus="true"')]:
            with self.subTest(xml=xml), self.assertRaises(ValidationError):
                inspect_package(bundle(xml, *ROUTE_FILES))

    def test_skip_after_mastery_changes_flow_but_not_direct_choice(self):
        self.upload(optional_xml(), *ROUTE_FILES)
        self.start()
        nav = self.save({**COMPLETE, 'cmi.success_status': 'passed'})['navigation']
        self.assertEqual(nav['next'], 'end')
        self.assertTrue(nav['items'][1]['available'])
        self.denied('quiz', 'continue')
        nav = self.start(nonce=self.nonce, activity='end', navigation='continue')
        self.assertEqual(nav['previous'], 'intro')
        self.assertEqual(self.start()['current'], 'end')
        self.assertEqual(self.start(nonce=self.nonce, activity='quiz', navigation='choice')['current'], 'quiz')
        self.save(COMPLETE)
        self.assertEqual(self.start()['current'], 'end')
        self.assertTrue(self.save(COMPLETE)['completed'])

    def test_skip_does_not_turn_missing_evidence_into_mastery(self):
        self.upload(optional_xml(), *ROUTE_FILES)
        self.start()
        self.assertEqual(self.save(COMPLETE)['navigation']['next'], 'quiz')
        self.denied('end', 'continue')
        self.assertEqual(self.start()['current'], 'quiz')

    def test_optional_lesson_remains_skipped_on_bounded_resume(self):
        self.upload(optional_xml(bounded=True), *ROUTE_FILES)
        self.start()
        nav = self.save({**COMPLETE, 'cmi.success_status': 'passed'})['navigation']
        self.assertEqual(nav['next'], 'end')
        self.denied('quiz', 'continue')
        self.assertEqual(self.start()['current'], 'end')
        self.assertTrue(self.save(COMPLETE)['completed'])
        self.assertFalse(ScormState.objects.filter(activity='quiz').exists())

    def test_skip_cannot_bypass_required_lessons_or_depart_with_unresolved_dependencies(self):
        for xml in (optional_xml().replace('rollupProgressCompletion="false"', 'rollupProgressCompletion="true"'),
                    optional_xml().replace('identifierref="r3">', 'identifierref="r3"><prerequisites>quiz</prerequisites>')):
            with self.subTest(xml=xml), self.assertRaises(ValidationError):
                inspect_package(bundle(xml, *ROUTE_FILES))

    def test_constant_hidden_choice_keeps_course_flow_and_direct_access_distinct(self):
        rule = stop_rule().replace('condition="satisfied" operator="not"', 'condition="always"').replace(
            'stopForwardTraversal', 'hiddenFromChoice')
        self.upload(sequence_xml(second=rule), *ROUTE_FILES)
        nav = self.start()
        self.assertNotIn('quiz', [item['id'] for item in nav['items']])
        self.denied('quiz')
        self.assertEqual(self.save(COMPLETE)['navigation']['next'], 'quiz')
        self.assertEqual(self.start(nonce=self.nonce, activity='quiz', navigation='continue')['current'], 'quiz')

    def test_skip_constant_uses_three_valued_logic_and_preserves_direct_choice(self):
        xml = optional_xml().replace('<ruleConditions>', '<ruleConditions conditionCombination="any">'
                                     '<ruleCondition condition="always"/>')
        self.upload(xml, *ROUTE_FILES)
        self.start()
        nav = self.save(COMPLETE)['navigation']
        self.assertEqual(nav['next'], 'end')
        self.assertTrue(nav['items'][1]['available'])
        self.assertEqual(self.start(nonce=self.nonce, activity='quiz', navigation='choice')['current'], 'quiz')

    def test_negated_constant_cannot_exempt_an_optional_sco(self):
        xml = optional_xml().replace('referencedObjective="goal" condition="satisfied"', 'operator="not" condition="always"')
        self.upload(xml, *ROUTE_FILES)
        self.start()
        self.assertEqual(self.save({**COMPLETE, 'cmi.success_status': 'passed'})['navigation']['next'], 'quiz')

    def test_constant_skip_cannot_remove_required_work_or_read_an_objective(self):
        for xml in [optional_xml().replace('condition="satisfied"', 'condition="always"'),
                    optional_xml().replace('referencedObjective="goal" condition="satisfied"', 'condition="always"')
                    .replace('rollupProgressCompletion="false"', 'rollupProgressCompletion="true"')]:
            with self.subTest(xml=xml), self.assertRaises(ValidationError):
                inspect_package(bundle(xml, *ROUTE_FILES))

    def test_own_completed_choice_is_hidden_on_resume_without_changing_flow(self):
        rule = stop_rule().replace('condition="satisfied" operator="not"', 'condition="completed"').replace(
            'stopForwardTraversal', 'hiddenFromChoice')
        self.upload(sequence_xml(first=rule), *ROUTE_FILES)
        self.start()
        self.save(COMPLETE)
        nav = self.start()
        self.assertEqual(nav['current'], 'quiz')
        self.assertEqual(nav['previous'], 'intro')
        self.assertNotIn('intro', [item['id'] for item in nav['items']])
        self.denied('intro')
        self.assertEqual(self.start(nonce=self.nonce, activity='intro', navigation='previous')['current'], 'intro')

    def test_own_attempted_choice_is_hidden_only_after_its_own_attempt(self):
        rule = stop_rule().replace('condition="satisfied" operator="not"', 'condition="attempted"').replace(
            'stopForwardTraversal', 'hiddenFromChoice')
        self.upload(sequence_xml(second=rule), *ROUTE_FILES)
        self.start()
        nav = self.save(COMPLETE)['navigation']
        self.assertEqual(nav['items'][1]['id'], 'quiz')
        self.start(nonce=self.nonce, activity='quiz', navigation='choice')
        self.save(COMPLETE)
        nav = self.start(nonce=self.nonce, activity='end', navigation='continue')
        self.assertNotIn('quiz', [item['id'] for item in nav['items']])
        self.denied('quiz', 'jump')

    def test_hidden_choice_preserves_flow_and_reappears_on_mapped_success(self):
        xml = MULTI.replace('action="disabled"', 'action="hiddenFromChoice"').replace('choice="false"', 'choice="true"')
        self.upload(xml, 'unit/intro.html', 'unit/lab.html')
        nav = self.start()
        self.assertEqual([item['id'] for item in nav['items']], ['intro'])
        self.denied('lab')
        nav = self.save({**COMPLETE, 'cmi.score.scaled': '0.70'})['navigation']
        self.assertEqual(nav['next'], 'lab')
        self.denied('lab')
        nav = self.start(nonce=self.nonce, activity='lab', navigation='continue')
        self.assertEqual(nav['current'], 'lab')
        self.assertEqual(nav['previous'], 'intro')
        self.start(nonce=self.nonce, activity='intro', navigation='previous')
        nav = self.save({**COMPLETE, 'cmi.score.scaled': '0.80'})['navigation']
        self.assertTrue(nav['items'][1]['available'])
        self.assertEqual(self.start(nonce=self.nonce, activity='lab', navigation='choice')['current'], 'lab')

    def test_jump_rechecks_objective_after_final_commit_and_rejects_unknown_targets(self):
        self.upload(MULTI.replace('choice="false"', 'choice="true"'), 'unit/intro.html', 'unit/lab.html')
        self.start()
        self.denied('lab', 'jump')
        self.save({**COMPLETE, 'cmi.score.scaled': '0.9'})
        self.denied('other', 'jump')
        self.assertEqual(self.start(nonce=self.nonce, activity='lab', navigation='jump')['current'], 'lab')

    def test_choice_is_scoped_to_eligible_activities_and_default_resumes_unfinished_work(self):
        self.upload(LEGACY, 'intro.html', 'lab.html')
        nav = self.start()
        self.assertEqual([r['available'] for r in nav['items']], [True, True, False])
        self.denied('three')
        self.denied('two', 'jump')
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

    def test_selection_is_persisted_per_registration_and_excludes_omitted_items(self):
        controls = '<randomizationControls selectionTiming="once" selectCount="2" randomizationTiming="once" reorderChildren="true"/>'
        self.upload(sequence_xml(controls), *ROUTE_FILES)
        nav = self.start()
        selected = [item['id'] for item in nav['items']]
        self.assertEqual(len(set(selected)), 2)
        missing, = set(ROUTE_NAMES) - set(selected)
        self.denied(missing)
        with override_settings(ROOT_URLCONF='config.content_urls'):
            self.assertEqual(self.content.get(f'/packages/{self.package.pk}/{missing}.html').status_code, 403)
        self.assertEqual(self.save(COMPLETE)['progress'], 50)
        old_session = self.client
        self.client = APIClient()
        self.client.force_login(self.learner)
        old_nonce = self.nonce
        nav = self.start()
        self.assertEqual(nav['current'], selected[1])
        self.assertEqual([item['id'] for item in nav['items']], selected)
        self.assertEqual(old_session.post(self.base + 'commit/', {'nonce': old_nonce, 'cmi': COMPLETE},
                                          format='json').status_code, 403)
        self.assertTrue(self.save(COMPLETE)['completed'])
        self.client.force_login(self.owner)
        self.assertFalse(any(item['completed'] for item in self.start()['items']))
        self.assertEqual(self.package.scormrun_set.count(), 2)

    def test_selection_rejects_ambiguous_controls_and_dependencies(self):
        for controls in ('selectCount="0" selectionTiming="once"', 'selectCount="4" selectionTiming="once"',
                         'selectCount="1"', 'reorderChildren="true"', 'randomizationTiming="sometimes"',
                         'selectionTiming="once"', 'selectionTiming="once" selectCount="two"'):
            with self.subTest(controls=controls), self.assertRaises(ValidationError):
                inspect_package(bundle(sequence_xml(f'<randomizationControls {controls}/>'), *ROUTE_FILES))
        xml = sequence_xml('<randomizationControls selectionTiming="once" selectCount="1"/>',
                           third='<prerequisites>intro</prerequisites>')
        with self.assertRaises(ValidationError):
            inspect_package(bundle(xml, *ROUTE_FILES))

    def test_nested_rollup_keeps_status_distinct_from_completion_and_weights_scores(self):
        rules = """<rollupRules>
          <rollupRule childActivitySet="atLeastPercent" minimumPercent="0.5">
            <rollupConditions><rollupCondition condition="completed"/></rollupConditions>
            <rollupAction action="completed"/>
          </rollupRule>
        </rollupRules>"""
        threshold = """<objectives><primaryObjective satisfiedByMeasure="true">
          <minNormalizedMeasure>0.8</minNormalizedMeasure>
        </primaryObjective></objectives>"""
        optional = '<sequencing><rollupRules rollupProgressCompletion="false" objectiveMeasureWeight="0"/></sequencing>'
        first = '<sequencing><rollupRules objectiveMeasureWeight="0.25"/></sequencing>'
        second = '<sequencing><rollupRules objectiveMeasureWeight="0.75"/></sequencing>'
        xml = sequence_xml(threshold, first=first, second=second, third=optional)
        xml = xml.replace('<item identifier="intro"', '<item identifier="pair"><item identifier="intro"')
        xml = xml.replace('<item identifier="end"', f'<sequencing>{rules}</sequencing></item><item identifier="end"')
        self.upload(xml, *ROUTE_FILES)
        nav = self.start()
        self.assertEqual(nav['rollup']['completion_status'], 'unknown')
        self.assertIsNone(nav['rollup']['score_scaled'])
        first_save = self.save({'cmi.score.scaled': '0.2', 'cmi.completion_status': 'incomplete'})
        self.assertFalse(first_save['completed'])
        self.assertEqual(first_save['navigation']['rollup']['success_status'], 'failed')
        self.start(nonce=self.nonce, activity='quiz')
        last = self.save({**COMPLETE, 'cmi.score.scaled': '1'})
        self.assertTrue(last['completed'])
        self.assertEqual(last['navigation']['rollup'], {
            'score_scaled': 0.8, 'success_status': 'passed', 'completion_status': 'completed',
        })
        self.assertEqual(self.start()['rollup']['score_scaled'], 0.8)

    def test_count_rollup_uses_three_valued_conditions_and_selected_members_only(self):
        rules = """<randomizationControls selectCount="2" selectionTiming="once"/>
        <rollupRules>
          <rollupRule childActivitySet="any">
            <rollupConditions><rollupCondition condition="satisfied" operator="not"/></rollupConditions>
            <rollupAction action="notSatisfied"/>
          </rollupRule>
          <rollupRule childActivitySet="atLeastCount" minimumCount="2">
            <rollupConditions conditionCombination="all">
              <rollupCondition condition="completed"/><rollupCondition condition="satisfied"/>
            </rollupConditions><rollupAction action="completed"/>
          </rollupRule>
        </rollupRules>"""
        self.upload(sequence_xml(rules), *ROUTE_FILES)
        nav = self.start()
        self.assertEqual(nav['rollup']['success_status'], 'unknown')
        first = self.save({**COMPLETE, 'cmi.success_status': 'failed'})
        self.assertEqual(first['navigation']['rollup']['success_status'], 'failed')
        self.start(nonce=self.nonce, activity=nav['items'][1]['id'])
        second = self.save({**COMPLETE, 'cmi.success_status': 'passed'})
        self.assertFalse(second['completed'])
        self.assertEqual(second['progress'], 99)
        self.start(nonce=self.nonce, activity=nav['current'])
        self.assertTrue(self.save({**COMPLETE, 'cmi.success_status': 'passed'})['completed'])

    def test_rollup_rejects_unknown_conditions_impossible_thresholds_and_no_participants(self):
        rule = """<rollupRules><rollupRule childActivitySet="atLeastCount" minimumCount="2">
          <rollupConditions><rollupCondition condition="completed"/></rollupConditions>
          <rollupAction action="completed"/></rollupRule></rollupRules>"""
        for before, after in [('minimumCount="2"', 'minimumCount="0"'), ('minimumCount="2"', 'minimumCount="4"'),
                              ('condition="completed"', 'condition="unsupported"'), ('action="completed"', 'action="exit"'),
                              ('<rollupRules>', '<rollupRules objectiveMeasureWeight="NaN">'),
                              ('<rollupAction', '<rollupAction action="completed"/><rollupAction')]:
            with self.subTest(after=after), self.assertRaises(ValidationError):
                inspect_package(bundle(sequence_xml(rule.replace(before, after)), *ROUTE_FILES))
        ignored = '<sequencing><rollupRules rollupProgressCompletion="false"/></sequencing>'
        with self.assertRaises(ValidationError):
            inspect_package(bundle(sequence_xml(first=ignored, second=ignored, third=ignored), *ROUTE_FILES))

    def test_failed_postcondition_requires_fresh_review_and_retry_across_relaunch(self):
        self.upload(sequence_xml(second=post_rule('previous')), *ROUTE_FILES)
        self.start()
        self.denied('end')
        self.save({**COMPLETE, 'cmi.location': 'before'})
        self.start(nonce=self.nonce, activity='quiz', navigation='continue')
        unknown = self.save(COMPLETE)
        self.assertIsNone(unknown['navigation']['next'])
        self.denied('end')
        failed = self.save({**COMPLETE, 'cmi.success_status': 'failed', 'cmi.location': 'failed answer',
                            'cmi.session_time': 'PT7S'})
        self.assertFalse(failed['completed'])
        self.assertEqual(failed['navigation']['action'], 'previous')
        self.assertEqual(failed['navigation']['next'], 'intro')
        self.denied('end', 'continue')
        self.denied('quiz')
        review = self.start()
        self.assertEqual(review['current'], 'intro')
        self.assertNotIn('cmi.location', self.config['cmi'])
        self.assertIsNone(review['next'])
        self.denied('quiz')
        self.save({'cmi.location': 'reviewing', 'cmi.exit': 'suspend'})
        self.assertEqual(self.start()['current'], 'intro')
        self.assertEqual(self.config['cmi']['cmi.location'], 'reviewing')
        ready = self.save(COMPLETE)
        self.assertEqual(ready['navigation']['action'], 'retry')
        self.assertEqual(ready['navigation']['next'], 'quiz')
        retry = self.start(nonce=self.nonce, activity='quiz', navigation='continue')
        self.assertIsNone(retry['next'])
        self.assertEqual(self.config['cmi']['cmi.entry'], 'ab-initio')
        self.assertEqual(self.config['cmi']['cmi.total_time'], 'PT7S')
        self.assertNotIn('cmi.location', self.config['cmi'])
        self.denied('end')
        self.assertEqual(self.save({**COMPLETE, 'cmi.success_status': 'passed'})['navigation']['next'], 'end')
        self.start(nonce=self.nonce, activity='end', navigation='continue')
        self.assertTrue(self.save(COMPLETE)['completed'])

    def test_failed_last_activity_retries_until_valid_scaled_score_reaches_threshold(self):
        condition = 'condition="objectiveMeasureLessThan" measureThreshold="0.75"'
        self.upload(sequence_xml(third=post_rule('retry', condition)), *ROUTE_FILES)
        self.start()
        self.save(COMPLETE)
        self.start(nonce=self.nonce, activity='quiz')
        self.save(COMPLETE)
        self.start(nonce=self.nonce, activity='end')
        for score in ('NaN', '1e1', '5'):
            unknown = self.save({**COMPLETE, 'cmi.score.scaled': score})
            self.assertFalse(unknown['completed'])
            self.assertEqual(unknown['navigation']['rollup']['completion_status'], 'incomplete')
        result = self.save({**COMPLETE, 'cmi.score.scaled': '0.74'})
        self.assertFalse(result['completed'])
        self.assertEqual(result['navigation']['action'], 'retry')
        self.assertEqual(result['navigation']['next'], 'end')
        self.denied('intro')
        self.start(nonce=self.nonce, activity='end', navigation='continue')
        self.assertNotIn('cmi.score.scaled', self.config['cmi'])
        self.assertTrue(self.save({**COMPLETE, 'cmi.score.scaled': '0.75'})['completed'])

    def test_retry_condition_checks_known_measure_without_passing_an_unknown_objective(self):
        rules = post_rule('retry', 'condition="objectiveMeasureKnown" operator="not"').replace(
            '</ruleConditions>', '<ruleCondition condition="objectiveStatusKnown" operator="not"/></ruleConditions>',
        ).replace('<ruleConditions>', '<ruleConditions conditionCombination="any">')
        self.upload(sequence_xml(first=rules), *ROUTE_FILES)
        self.start()
        missing = self.save({**COMPLETE, 'cmi.success_status': 'passed'})['navigation']
        self.assertEqual(missing['action'], 'retry')
        self.start()
        missing = self.save({**COMPLETE, 'cmi.score.scaled': '0.9'})['navigation']
        self.assertEqual(missing['action'], 'retry')
        self.start()
        done = self.save({**COMPLETE, 'cmi.success_status': 'passed', 'cmi.score.scaled': '0.9'})['navigation']
        self.assertEqual(done['next'], 'quiz')
        for name in ('attempted', 'activityProgressKnown'):
            with self.subTest(name=name), self.assertRaises(ValidationError):
                inspect_package(bundle(sequence_xml(first=post_rule('retry', f'condition="{name}"')), *ROUTE_FILES))

    def abandon(self, action='abandon', **override):
        return self.client.post(self.base + 'commit/', {
            'nonce': self.nonce, 'cmi': {}, 'navigation_request': action, 'terminated': True, **override,
        }, format='json')

    def test_discard_is_terminal_idempotent_and_cannot_erase_a_bookmark_or_replenish_time(self):
        policy = '<sequencing><limitConditions attemptAbsoluteDurationLimit="PT1M"/></sequencing>'
        self.upload(sequence_xml(first=policy), *ROUTE_FILES)
        self.start()
        self.save({'cmi.location': 'saved', 'cmi.session_time': 'PT7S'})
        for bad in [{'cmi': COMPLETE}, {'terminated': False}, {'navigation_request': []}]:
            self.assertEqual(self.abandon(**bad).status_code, 400)
        self.assertEqual(self.abandon(sequence=2).status_code, 200)
        self.assertEqual(self.abandon(sequence=2).status_code, 200)
        self.assertEqual(self.abandon(sequence=1).status_code, 409)
        self.assertEqual(self.abandon(sequence=3, navigation_request=None, cmi=COMPLETE).status_code, 409)
        self.denied('quiz', 'jump')
        self.assertEqual(self.start()['current'], 'intro')
        self.assertEqual(self.config['cmi']['cmi.location'], 'saved')
        self.assertEqual(self.config['cmi']['cmi.total_time'], 'PT7S')
        self.assertEqual(self.config['time_limit_ms'], 53000)

    def test_exit_all_cannot_turn_a_required_final_retry_into_course_credit(self):
        self.upload(linear_xml(third=limited()), *ROUTE_FILES)
        for activity in ('intro', 'quiz'):
            self.assertEqual(self.start()['current'], activity)
            self.save(COMPLETE)
        self.assertEqual(self.start()['current'], 'end')
        result = self.abandon('exitAll', cmi={**COMPLETE, 'cmi.success_status': 'failed'})
        self.assertEqual(result.status_code, 200)
        self.assertFalse(result.data['completed'])
        self.assertEqual(result.data['navigation']['rollup']['completion_status'], 'incomplete')
        self.assertFalse(self.save(COMPLETE)['completed'])
        self.assertEqual(self.client.post(self.base + 'launch/', {}, format='json').status_code, 403)

    def test_exit_all_saves_work_but_cannot_advance_or_grant_completion(self):
        self.upload(linear_xml(), *ROUTE_FILES)
        self.start()
        data = {**COMPLETE, 'cmi.location': 'final'}
        self.assertEqual(self.abandon('exitAll', terminated=False, cmi=data).status_code, 400)
        result = self.abandon('exitAll', cmi=data)
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.data['navigation']['action'], 'exitAll')
        self.assertIsNone(result.data['navigation']['next'])
        self.assertFalse(result.data['completed'])
        self.assertEqual(ScormState.objects.get().cmi['cmi.location'], 'final')
        self.denied('quiz', 'continue')
        self.assertEqual(self.client.post(self.base + 'launch/', {}, format='json').status_code, 403)

    def test_abandon_charges_only_bounded_lesson_and_abandon_all_exhausts_root(self):
        self.upload(linear_xml(second=limited()), *ROUTE_FILES)
        self.start()
        self.save(COMPLETE)
        self.assertEqual(self.start()['current'], 'quiz')
        self.assertEqual(self.abandon().status_code, 200)
        self.denied('end', 'continue')
        self.denied('quiz', 'continue')
        retry = self.start()
        self.assertEqual(retry['current'], 'quiz')
        self.assertEqual(retry['attempt'], {'number': 2, 'limit': 2})
        self.assertTrue(retry['items'][0]['completed'])
        self.assertEqual(self.abandon('abandonAll').status_code, 200)
        self.assertEqual(self.client.post(self.base + 'launch/', {}, format='json').status_code, 403)

    def test_abandon_all_skips_remaining_leaf_retries_and_opens_a_new_root(self):
        self.upload(linear_xml(second=limited(), limit=2), *ROUTE_FILES)
        self.start()
        self.save(COMPLETE)
        self.assertEqual(self.start()['current'], 'quiz')
        self.assertEqual(self.abandon('abandonAll').status_code, 200)
        new = self.start()
        self.assertEqual(new['current'], 'intro')
        self.assertEqual(new['attempt']['number'], 2)
        self.assertFalse(new['items'][0]['completed'])

    def test_legacy_sco_cannot_discard_with_2004_navigation(self):
        self.upload(LEGACY, 'intro.html', 'lab.html')
        self.start()
        self.assertEqual(self.abandon().status_code, 400)
        self.assertEqual(ScormSession.objects.get().sequence, 0)

    def test_explicit_delivery_controls_only_fill_missing_outcomes_on_normal_termination(self):
        automatic = '<sequencing><deliveryControls/></sequencing>'
        manual = '<sequencing><deliveryControls completionSetByContent="true" objectiveSetByContent="1"/></sequencing>'
        self.upload(sequence_xml(first=automatic, second=manual), *ROUTE_FILES)
        self.start()
        for final, data in [(False, {}), (True, {'cmi.exit': 'suspend'}), (True, {'cmi.exit': 'time-out'}),
                            (True, {'cmi.completion_status': 'incomplete', 'cmi.success_status': 'failed'})]:
            self.save_delivery(final, data)
            state = ScormState.objects.get(activity='intro')
            self.assertFalse(state.satisfied)
            self.assertNotEqual(state.progress, 100)
        nav = self.save_delivery(True, {'cmi.completion_status': 'unknown', 'cmi.success_status': 'unknown'})
        self.assertEqual(nav['next'], 'quiz')
        self.assertTrue(ScormState.objects.get(activity='intro').satisfied)
        self.start(nonce=self.nonce, activity='quiz')
        self.assertIsNone(self.save_delivery(True, {})['next'])
        self.assertFalse(ScormState.objects.get(activity='quiz').satisfied)

    def save_delivery(self, terminated, data):
        response = self.client.post(self.base + 'commit/', {
            'nonce': self.nonce, 'terminated': terminated, 'cmi': data,
        }, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        return response.data['navigation']

    def test_delivery_does_not_manufacture_a_missing_measured_result(self):
        first = """<sequencing><objectives><primaryObjective satisfiedByMeasure="true">
          <minNormalizedMeasure>0.8</minNormalizedMeasure></primaryObjective></objectives>
          <deliveryControls completionSetByContent="false"/></sequencing>"""
        self.upload(sequence_xml(first=first), *ROUTE_FILES)
        self.start()
        self.assertEqual(self.save_delivery(True, {})['next'], 'quiz')
        self.assertFalse(ScormState.objects.get(activity='intro').satisfied)
        self.save_delivery(True, {'cmi.score.scaled': '.8'})
        self.assertTrue(ScormState.objects.get(activity='intro').satisfied)

    def test_single_activity_delivery_rules_are_separate_from_the_learner_data_model(self):
        xml = sequence_xml(first='<sequencing><deliveryControls objectiveSetByContent="true"/></sequencing>')
        for key, resource, index in [('quiz', 'quiz.html', 2), ('end', 'end.html', 3)]:
            xml = xml.replace(f'<item identifier="{key}" identifierref="r{index}"></item>', '')
            xml = xml.replace(f'<resource identifier="r{index}" scormtype="sco" href="{resource}"/>', '')
        self.upload(xml, 'intro.html')
        response = self.client.post(self.base + 'launch/', {}, format='json')
        self.assertEqual(response.status_code, 200)
        self.assertNotIn('navigation', response.data)
        saved = self.client.post(self.base + 'commit/', {
            'nonce': response.data['nonce'], 'terminated': True, 'cmi': {},
        }, format='json')
        self.assertTrue(saved.data['completed'])
        self.assertEqual(ScormState.objects.get().cmi, COMPLETE)

    def test_optional_chapter_skip_preserves_choice_without_granting_credit(self):
        self.upload(optional_chapter(), *ROUTE_FILES, 'final.html')
        self.start()
        self.assertEqual(self.save(COMPLETE)['navigation']['next'], 'quiz')
        passed = self.save({**COMPLETE, 'cmi.score.scaled': '.9'})['navigation']
        self.assertEqual(passed['next'], 'final')
        self.assertEqual(passed['progress'], 50)
        self.assertFalse(passed['items'][2]['completed'])
        direct = self.start(nonce=self.nonce, activity='end', navigation='choice')
        self.assertEqual(direct['current'], 'end')
        self.assertEqual(self.start()['current'], 'final')
        self.assertTrue(self.save(COMPLETE)['completed'])

    def test_bounded_flow_skips_optional_chapter_and_resumes_after_it(self):
        self.upload(optional_chapter(bounded=True), *ROUTE_FILES, 'final.html')
        self.start()
        nav = self.save({**COMPLETE, 'cmi.score.scaled': '.8'})['navigation']
        self.assertEqual(nav['next'], 'final')
        self.denied('quiz', 'continue')
        self.assertEqual(self.start()['current'], 'final')
        self.assertTrue(self.save(COMPLETE)['completed'])

    def test_chapter_skip_cannot_bypass_credit_or_a_later_dependency(self):
        for old, new in [
            ('rollupProgressCompletion="false"', 'rollupProgressCompletion="true"'),
            ('rollupObjectiveSatisfied="false"', 'rollupObjectiveSatisfied="true"'),
            ('identifierref="r4"/>', 'identifierref="r4"><prerequisites>end</prerequisites></item>'),
        ]:
            with self.subTest(old=old), self.assertRaises(ValidationError):
                inspect_package(bundle(optional_chapter().replace(old, new), *ROUTE_FILES, 'final.html'))

    def test_chapter_score_gate_covers_all_descendants_and_allows_exact_threshold(self):
        self.upload(chapter_xml(), *ROUTE_FILES)
        self.assertEqual([item['available'] for item in self.start()['items']], [True, False, False])
        self.save({**COMPLETE, 'cmi.score.scaled': '.74'})
        self.denied('quiz', 'continue')
        self.denied('end', 'jump')
        self.assertEqual(self.start()['current'], 'intro')
        nav = self.save({**COMPLETE, 'cmi.score.scaled': '.75'})['navigation']
        self.assertEqual([item['available'] for item in nav['items']], [True, True, True])
        self.assertEqual(self.start(nonce=self.nonce, activity='end', navigation='choice')['current'], 'end')

    def test_chapter_hidden_from_choice_still_allows_sequential_navigation(self):
        self.upload(chapter_xml(action='hiddenFromChoice'), *ROUTE_FILES)
        self.assertEqual(len(self.start()['items']), 1)
        self.assertEqual(self.save(COMPLETE)['navigation']['next'], 'quiz')
        self.denied('quiz', 'choice')
        self.start(nonce=self.nonce, activity='quiz', navigation='continue')
        self.denied('end', 'jump')
        self.assertEqual(self.save(COMPLETE)['navigation']['next'], 'end')

    def test_chapter_gate_remains_active_in_bounded_flow(self):
        self.upload(chapter_xml(bounded=True), *ROUTE_FILES)
        self.start()
        self.assertIsNone(self.save(COMPLETE)['navigation']['next'])
        self.assertEqual(self.start()['current'], 'intro')
        self.assertEqual(self.save({**COMPLETE, 'cmi.score.scaled': '.8'})['navigation']['next'], 'quiz')
        self.assertEqual(self.start()['current'], 'quiz')

    def test_stop_forward_traversal_keeps_the_gate_reachable_and_blocks_later_choices(self):
        self.upload(sequence_xml(second=stop_rule()), *ROUTE_FILES)
        first = self.start()
        self.assertEqual([item['available'] for item in first['items']], [True, True, False])
        self.denied('end', 'jump')
        self.save(COMPLETE)
        self.start(nonce=self.nonce, activity='quiz', navigation='continue')
        failed = self.save({**COMPLETE, 'cmi.success_status': 'failed'})['navigation']
        self.assertIsNone(failed['next'])
        self.assertEqual(failed['previous'], 'intro')
        self.denied('end', 'choice')
        self.assertEqual(self.start()['current'], 'quiz')
        self.assertEqual(self.save({**COMPLETE, 'cmi.success_status': 'passed'})['navigation']['next'], 'end')
        self.assertEqual(self.start(nonce=self.nonce, activity='end', navigation='jump')['current'], 'end')

    def test_stop_forward_traversal_blocks_bounded_exit_until_evidence_is_available(self):
        self.upload(linear_xml(first=stop_rule()), *ROUTE_FILES)
        self.start()
        self.assertIsNone(self.save(COMPLETE)['navigation']['next'])
        self.denied('quiz', 'continue')
        self.assertEqual(self.start()['current'], 'intro')
        self.assertEqual(self.save({**COMPLETE, 'cmi.success_status': 'passed'})['navigation']['next'], 'quiz')

    def test_nested_checkpoint_waits_for_the_selected_chapter_rollup(self):
        self.upload(checkpoint_xml(), *ROUTE_FILES)
        self.start()
        self.denied('end', 'jump')
        self.save({**COMPLETE, 'cmi.success_status': 'passed'})
        self.start(nonce=self.nonce, navigation='continue', activity='quiz')
        result = self.save({**COMPLETE, 'cmi.success_status': 'failed'})
        self.assertIsNone(result['navigation']['next'])
        self.denied('end', 'choice')
        self.save({**COMPLETE, 'cmi.success_status': 'passed'})
        self.start(nonce=self.nonce, activity='end', navigation='jump')
        self.assertTrue(self.save(COMPLETE)['completed'])

    def test_chapter_conditions_use_three_valued_all_and_any(self):
        for mode in ('all', 'any'):
            with self.subTest(mode=mode):
                xml = checkpoint_xml(bounded=False).replace(
                    '<ruleConditions>', f'<ruleConditions conditionCombination="{mode}">'
                    '<ruleCondition condition="completed" operator="not"/>')
                self.upload(xml, *ROUTE_FILES)
                self.start()
                self.save(COMPLETE)
                self.start(nonce=self.nonce, navigation='continue', activity='quiz')
                nav = self.save({**COMPLETE, 'cmi.success_status': 'failed'})['navigation']
                self.assertEqual(nav['next'], 'end' if mode == 'all' else None)
                self.package.delete()

    def test_impossible_chapter_checkpoint_fails_before_publishing(self):
        xml = checkpoint_xml().replace('condition="satisfied" operator="not"', 'condition="completed"')
        with self.assertRaises(ValidationError):
            inspect_package(bundle(xml, *ROUTE_FILES))

    def test_unreachable_forward_gate_is_rejected_before_an_attempt(self):
        for rule in [stop_rule().replace('satisfied', 'always'),
                     stop_rule().replace('satisfied', 'objectiveMeasureLessThan').replace(
                         'operator="not"', 'operator="not" measureThreshold="-1"')]:
            with self.subTest(rule=rule), self.assertRaises(ValidationError):
                inspect_package(bundle(sequence_xml(first=rule), *ROUTE_FILES))

    def test_mixed_objective_any_requires_both_sources_to_be_ready(self):
        self.upload(mixed_xml('any'), *ROUTE_FILES)
        self.start()
        self.assertIsNone(self.save({**COMPLETE, 'cmi.score.scaled': '.7'})['navigation']['next'])
        self.assertEqual(self.save({**COMPLETE, 'cmi.score.scaled': '.8'})['navigation']['next'], 'quiz')
        self.start(nonce=self.nonce, activity='quiz', navigation='continue')
        self.assertIsNone(self.save({**COMPLETE, 'cmi.success_status': 'failed'})['navigation']['next'])
        self.assertEqual(self.save({**COMPLETE, 'cmi.success_status': 'passed'})['navigation']['next'], 'end')

    def test_mixed_objective_all_can_be_repaired_by_the_second_writer(self):
        self.upload(mixed_xml('all'), *ROUTE_FILES)
        self.start()
        self.assertEqual(self.save({**COMPLETE, 'cmi.score.scaled': '.65'})['navigation']['next'], 'quiz')
        self.start(nonce=self.nonce, activity='quiz', navigation='continue')
        self.assertIsNone(self.save(COMPLETE)['navigation']['next'])
        self.assertEqual(self.save({**COMPLETE, 'cmi.success_status': 'passed'})['navigation']['next'], 'end')

    def test_mapped_measure_visibility_is_distinct_from_forward_flow(self):
        xml = measured_xml().replace('action="disabled"', 'action="hiddenFromChoice"')
        self.upload(xml, *ROUTE_FILES)
        self.assertEqual(len(self.start()['items']), 2)
        self.save({**COMPLETE, 'cmi.score.scaled': '.70'})
        self.start(nonce=self.nonce, activity='quiz', navigation='continue')
        self.assertEqual(self.save(COMPLETE)['navigation']['next'], 'end')
        self.denied('end', 'jump')
        self.assertEqual(self.start(nonce=self.nonce, activity='end', navigation='continue')['current'], 'end')

    def test_skip_uses_known_measure_and_keeps_optional_material_available_by_choice(self):
        xml = optional_xml().replace('writeSatisfiedStatus', 'writeNormalizedMeasure').replace(
            'condition="satisfied"', 'condition="objectiveMeasureGreaterThan" measureThreshold=".8"')
        self.upload(xml, *ROUTE_FILES)
        self.start()
        self.assertEqual(self.save(COMPLETE)['navigation']['next'], 'quiz')
        self.assertEqual(self.save({**COMPLETE, 'cmi.score.scaled': '.8'})['navigation']['next'], 'quiz')
        self.assertEqual(self.save({**COMPLETE, 'cmi.score.scaled': '.81'})['navigation']['next'], 'end')
        self.assertEqual(self.start(nonce=self.nonce, activity='quiz', navigation='choice')['current'], 'quiz')

    def test_shared_score_uses_last_available_publication_for_this_registration(self):
        xml = multiple_writers_xml().replace('forwardOnly="true"', 'forwardOnly="false"')
        self.upload(xml, *ROUTE_FILES)
        ScormState.objects.create(package=self.package, user=self.owner, activity='quiz',
                                  cmi={'cmi.score.scaled': '1'}, progress=100)
        self.assertFalse(self.start()['items'][2]['available'])
        self.save({**COMPLETE, 'cmi.score.scaled': '.9'})
        self.start(nonce=self.nonce, activity='quiz')
        self.assertTrue(self.save(COMPLETE)['navigation']['items'][2]['available'])
        self.save({**COMPLETE, 'cmi.score.scaled': '.5'})
        self.denied('end', 'jump')
        self.start(nonce=self.nonce, activity='intro')
        self.assertTrue(self.save({**COMPLETE, 'cmi.score.scaled': '.8'})['navigation']['items'][2]['available'])
        self.assertEqual(self.start(nonce=self.nonce, activity='end', navigation='jump')['current'], 'end')

    def test_shared_score_forward_path_stops_only_at_the_last_available_writer(self):
        self.upload(multiple_writers_xml(bounded=True), *ROUTE_FILES)
        self.start()
        self.assertEqual(self.save({**COMPLETE, 'cmi.score.scaled': '.6'})['navigation']['next'], 'quiz')
        self.assertEqual(self.start()['current'], 'quiz')
        self.assertIsNone(self.save(COMPLETE)['navigation']['next'])
        self.assertEqual(self.save({**COMPLETE, 'cmi.score.scaled': '.75'})['navigation']['next'], 'end')

    def test_global_measure_requires_real_score_and_unlocks_at_exact_threshold(self):
        self.upload(measured_xml(), *ROUTE_FILES)
        self.start()
        for score in (None, 'NaN', '3.0', '0.749999'):
            data = {**COMPLETE, 'cmi.success_status': 'passed'}
            if score is not None:
                data['cmi.score.scaled'] = score
            result = self.save(data)['navigation']
            self.assertIsNone(result['next'])
            self.denied('end', 'jump')
            self.assertEqual(self.start()['current'], 'intro')
        self.assertEqual(self.save({**COMPLETE, 'cmi.score.scaled': '0.75'})['navigation']['next'], 'quiz')
        self.start(nonce=self.nonce, activity='quiz', navigation='continue')
        self.assertEqual(self.save(COMPLETE)['navigation']['next'], 'end')
        self.assertEqual(self.start(nonce=self.nonce, activity='end', navigation='jump')['current'], 'end')

    def test_bounded_global_measure_holds_at_the_writer_across_relaunch(self):
        self.upload(measured_xml(bounded=True), *ROUTE_FILES)
        self.start()
        self.assertIsNone(self.save({**COMPLETE, 'cmi.score.scaled': '.7'})['navigation']['next'])
        self.assertEqual(self.start()['current'], 'intro')
        self.assertEqual(self.save({**COMPLETE, 'cmi.score.scaled': '.8'})['navigation']['next'], 'quiz')
        self.assertEqual(self.start()['current'], 'quiz')
        self.assertEqual(self.save(COMPLETE)['navigation']['next'], 'end')

    def test_measure_mappings_cannot_read_unpublished_fields_or_invalid_thresholds(self):
        for old, new in [
            ('readNormalizedMeasure="true"', 'readNormalizedMeasure="false"'),
            ('writeNormalizedMeasure="true"', 'writeSatisfiedStatus="true"'),
            ('measureThreshold="0.75"', 'measureThreshold="NaN"'),
            ('measureThreshold="0.75"', 'measureThreshold="1.2"'),
            ('measureThreshold="0.75"', ''),
            ('readNormalizedMeasure="true"', 'readNormalizedMeasure="sometimes"'),
        ]:
            with self.subTest(new=new), self.assertRaises(ValidationError):
                inspect_package(bundle(measured_xml().replace(old, new), *ROUTE_FILES))

    def test_untracked_reader_has_no_credit_or_answer_state_and_does_not_block_flow(self):
        self.check_untracked(sequence_xml)

    def test_untracked_flow_does_not_skip_a_required_bounded_lesson(self):
        self.check_untracked(linear_xml)

    def check_untracked(self, manifest):
        reader = '<sequencing><deliveryControls tracked="false"/></sequencing>'
        self.upload(manifest(second=reader), *ROUTE_FILES)
        self.start()
        self.save(COMPLETE)
        nav = self.start(nonce=self.nonce, navigation='continue', activity='quiz')
        self.assertEqual(nav['next'], 'end')
        self.assertEqual(self.config['cmi']['cmi.credit'], 'no-credit')
        nav = self.save_delivery(True, {**COMPLETE, 'cmi.success_status': 'passed', 'cmi.score.scaled': '.9',
                                        'cmi.session_time': 'PT8M', 'cmi.location': 'sensitive'})
        self.assertEqual(nav['next'], 'end')
        self.assertFalse(nav['items'][1]['completed'])
        self.assertIsNone(nav['rollup']['score_scaled'])
        self.assertEqual(nav['progress'], 50)
        self.assertFalse(ScormState.objects.filter(activity='quiz').exists())
        session = ScormSession.objects.get(activity='quiz')
        self.assertFalse(any(key.startswith('cmi.') for key in session.results))
        self.assertEqual(session.centiseconds, 0)
        self.start(nonce=self.nonce, navigation='continue', activity='end')
        self.assertTrue(self.save(COMPLETE)['completed'])

    def test_untracked_item_cannot_supply_a_required_objective(self):
        xml = MULTI.replace('<imsss:objectives>', '<imsss:deliveryControls tracked="false"/><imsss:objectives>', 1)
        with self.assertRaises(ValidationError):
            inspect_package(bundle(xml, 'unit/intro.html', 'unit/lab.html'))

    def test_delivery_controls_reject_bad_booleans_unknown_fields_and_duplicates(self):
        for controls in ['<deliveryControls tracked="maybe"/>', '<deliveryControls bogus="true"/>',
                         '<deliveryControls/><deliveryControls/>', '<deliveryControls><unknown/></deliveryControls>']:
            with self.subTest(controls=controls), self.assertRaises(ValidationError):
                inspect_package(bundle(sequence_xml(first=f'<sequencing>{controls}</sequencing>'), *ROUTE_FILES))

    def test_bounded_retry_charges_new_attempts_only_and_locks_the_final_exit(self):
        self.upload(linear_xml(second=limited()), *ROUTE_FILES)
        self.start()
        self.denied('end')
        self.save({**COMPLETE, 'cmi.location': 'keep'})
        self.assertEqual(self.start()['current'], 'quiz')
        failed = {**COMPLETE, 'cmi.success_status': 'failed', 'cmi.location': 'private'}
        paused = self.save({**failed, 'cmi.exit': 'suspend'})['navigation']
        self.assertIsNone(paused['next'])
        self.assertEqual(self.start()['current'], 'quiz')
        self.assertEqual(self.config['cmi']['cmi.entry'], 'resume')
        retry = self.save(failed)['navigation']
        self.assertEqual((retry['action'], retry['next']), ('retry', 'quiz'))
        self.denied('end', 'continue')
        # A second save in the same launch cannot revoke or charge the failed attempt.
        changed = self.save({**COMPLETE, 'cmi.success_status': 'passed'})
        self.assertEqual(changed['navigation'], retry)
        self.start(nonce=self.nonce, navigation='continue', activity='quiz')
        self.assertEqual(self.config['cmi']['cmi.entry'], 'ab-initio')
        self.assertNotIn('cmi.location', self.config['cmi'])
        self.assertEqual(ScormState.objects.get(activity='intro').cmi['cmi.location'], 'keep')
        final = self.save(failed)
        self.assertEqual(final['navigation']['action'], 'exitAll')
        self.assertFalse(final['completed'])
        self.assertIsNone(final['navigation']['next'])
        self.denied('quiz', 'continue')
        self.denied('end')
        self.assertEqual(self.client.post(self.base + 'launch/', {}, format='json').status_code, 403)
        self.client.force_login(self.owner)
        self.assertEqual(self.start()['current'], 'intro')

    def test_limited_attempts_freeze_on_termination_and_reject_false_completion(self):
        rules = limited('exitAll', 1).replace('condition="satisfied" operator="not"', 'condition="attemptLimitExceeded"')
        self.upload(linear_xml(third=rules), *ROUTE_FILES)
        self.start()
        for target in ('quiz', 'end'):
            self.save(COMPLETE)
            self.assertEqual(self.start()['current'], target)
        bad = self.client.post(self.base + 'commit/', {
            'nonce': self.nonce, 'cmi': COMPLETE, 'terminated': 'false',
        }, format='json')
        self.assertEqual(bad.status_code, 400)
        pending = self.client.post(self.base + 'commit/', {
            'nonce': self.nonce, 'cmi': COMPLETE, 'terminated': False,
        }, format='json')
        self.assertEqual(pending.status_code, 200)
        self.assertFalse(pending.data['completed'])
        done = self.save(COMPLETE)
        self.assertEqual(done['navigation']['action'], 'exitAll')
        self.assertTrue(done['completed'])
        self.assertEqual(self.client.post(self.base + 'launch/', {}, format='json').status_code, 403)

    def test_bounded_draw_is_pinned_across_resume_and_retry_all(self):
        controls = '<randomizationControls selectionTiming="once" selectCount="2" randomizationTiming="once" reorderChildren="true"/>'
        self.upload(linear_xml(third=post_rule('retryAll'), root_rules=controls, limit=2), *ROUTE_FILES)
        with patch('training.scorm_sequence.SystemRandom.sample', return_value=[2, 1]):
            nav = self.start()
        self.assertEqual([item['id'] for item in nav['items']], ['end', 'quiz'])
        self.assertEqual(nav['current'], 'end')
        self.denied('intro')
        self.save({'cmi.location': 'bookmark', 'cmi.exit': 'suspend'})
        self.assertEqual(self.start()['current'], 'end')
        self.assertEqual(self.config['cmi']['cmi.location'], 'bookmark')
        failed = self.save({**COMPLETE, 'cmi.success_status': 'failed'})
        self.assertEqual(failed['navigation']['next'], 'end')
        self.assertEqual(self.start()['attempt'], {'number': 2, 'limit': 2})
        self.assertNotIn('cmi.location', self.config['cmi'])
        self.assertEqual(self.save({**COMPLETE, 'cmi.success_status':'passed'})['navigation']['next'], 'quiz')
        self.assertEqual(self.start()['current'], 'quiz')
        self.assertTrue(self.save(COMPLETE)['completed'])
        self.assertFalse(ScormState.objects.filter(activity='intro').exists())

    def test_bounded_group_reset_uses_selected_span_instead_of_source_offsets(self):
        rules = limited().replace('</sequencing>', '<randomizationControls selectionTiming="once" selectCount="1"/></sequencing>')
        self.upload(grouped_xml(rules), *ROUTE_FILES)
        with patch('training.scorm_sequence.SystemRandom.sample', return_value=[1]):
            self.assertEqual(self.start()['current'], 'intro')
        self.save({**COMPLETE, 'cmi.location': 'finished'})
        self.assertEqual(self.start()['current'], 'end')
        self.denied('quiz')
        retry = self.save({**COMPLETE, 'cmi.success_status': 'failed'})['navigation']
        self.assertEqual((retry['next'], retry['retry_scope']), ('end', 'unit'))
        self.assertEqual(self.start()['current'], 'end')
        self.assertEqual(ScormState.objects.get(activity='intro').cmi['cmi.location'], 'finished')
        self.assertTrue(self.save({**COMPLETE, 'cmi.success_status': 'passed'})['completed'])

    def test_new_unit_attempt_redraws_without_changing_completed_siblings(self):
        rules = limited().replace('</sequencing>', '<randomizationControls selectionTiming="onEachNewAttempt" selectCount="1"/></sequencing>')
        self.upload(grouped_xml(rules), *ROUTE_FILES)
        with patch('training.scorm_sequence.SystemRandom.sample', side_effect=[[1], [0]]) as draw:
            self.assertEqual(self.start()['current'], 'intro')
            self.save({**COMPLETE, 'cmi.location': 'finished'})
            self.assertEqual(self.start()['current'], 'end')
            self.assertEqual(self.start()['current'], 'end')
            move = self.save({**COMPLETE, 'cmi.success_status': 'failed'})['navigation']
            self.denied('quiz', 'continue')
            nav = self.start(nonce=self.nonce, activity=move['next'], navigation='continue')
            self.assertEqual(nav['current'], 'quiz')
            self.assertEqual(nav['attempt']['number'], 2)
            self.assertEqual([item['id'] for item in nav['items']], ['intro', 'quiz'])
            self.assertEqual(self.start()['current'], 'quiz')
            self.denied('end')
            self.assertEqual(draw.call_count, 2)
        self.assertEqual(ScormState.objects.get(activity='intro').cmi['cmi.location'], 'finished')
        self.assertEqual(ScormState.objects.get(activity='end').cmi, {})
        self.assertTrue(self.save({**COMPLETE, 'cmi.success_status': 'passed'})['completed'])

    def test_malformed_pinned_choices_cannot_replace_a_sealed_draw_or_clear_work(self):
        rules = '<randomizationControls selectionTiming="once" selectCount="2" randomizationTiming="onEachNewAttempt" reorderChildren="true"/>'
        self.upload(linear_xml(first=post_rule('retryAll'), root_rules=rules, limit=2), *ROUTE_FILES)
        with patch('training.scorm_sequence.SystemRandom.sample', return_value=[0, 2]):
            self.start()
        self.save({**COMPLETE, 'cmi.success_status': 'failed', 'cmi.location': 'saved'})
        run = self.package.scormrun_set.get()
        for bad in ([], {'root': None}, {'root': [0]}, {'root': [0, 5]}, {'root': [0, -1]},
                    {'root': [True, 2]}, {'root': [2, 2]}, {'root': [{}, 0]}):
            with self.subTest(choices=bad):
                self.package.scormrun_set.update(pinned_choices=bad)
                self.assertEqual(self.client.post(self.base + 'launch/', {}, format='json').status_code, 403)
                self.assertEqual(self.package.scormrun_set.get().session_id, run.session_id)
                self.assertEqual(ScormState.objects.get(activity='intro').cmi['cmi.location'], 'saved')

    def test_retry_all_shuffles_only_the_original_selection(self):
        rules = '<randomizationControls selectionTiming="once" selectCount="2" randomizationTiming="onEachNewAttempt" reorderChildren="true"/>'
        self.upload(linear_xml(first=post_rule('retryAll'), root_rules=rules, limit=2), *ROUTE_FILES)
        with patch('training.scorm_sequence.SystemRandom.sample', side_effect=[[0, 2], [1, 0]]):
            self.assertEqual(self.start()['current'], 'intro')
            self.save({**COMPLETE, 'cmi.success_status': 'failed'})
            nav = self.start()
            self.assertEqual([item['id'] for item in nav['items']], ['end', 'intro'])
            self.assertEqual(nav['current'], 'end')
            self.assertEqual(self.start()['current'], 'end')
            self.denied('quiz')

    def test_bounded_flow_holds_at_a_required_objective_even_before_an_intermediate_lesson(self):
        xml = MULTI.replace(' </organization>', ' <sequencing><controlMode flow="true" choice="false" forwardOnly="true"/>'
                            '<limitConditions attemptLimit="2"/></sequencing></organization>')
        xml = xml.replace('<item identifier="lab"', '<item identifier="notes" identifierref="r3"/><item identifier="lab"')
        xml = xml.replace('</resources>', '<resource identifier="r3" scormtype="sco" href="notes.html"/></resources>')
        self.upload(xml, 'unit/intro.html', 'unit/notes.html', 'unit/lab.html')
        self.start()
        self.assertIsNone(self.save({**COMPLETE, 'cmi.score.scaled': '0.79'})['navigation']['next'])
        self.denied('notes', 'continue')
        self.denied('lab')
        self.assertEqual(self.start()['current'], 'intro')
        self.assertEqual(self.save({**COMPLETE, 'cmi.score.scaled': '0.8'})['navigation']['next'], 'notes')
        self.assertEqual(self.start()['current'], 'notes')
        self.save(COMPLETE)
        self.assertEqual(self.start()['current'], 'lab')
        self.assertTrue(self.save(COMPLETE)['completed'])

    def test_exit_parent_cannot_skip_a_requirement_of_a_later_sibling(self):
        xml = linear_xml(first=post_rule('exitParent'), third='<prerequisites>quiz</prerequisites>')
        xml = xml.replace('<item identifier="intro"', '<item identifier="unit"><item identifier="intro"')
        xml = xml.replace('<item identifier="end"', '</item><item identifier="end"')
        self.upload(xml, *ROUTE_FILES)
        self.start()
        nav = self.save({**COMPLETE, 'cmi.success_status': 'failed'})['navigation']
        self.assertIsNone(nav['next'])
        self.denied('end', 'continue')
        self.assertEqual(self.start()['current'], 'intro')
        self.save({**COMPLETE, 'cmi.success_status': 'passed'})
        self.assertEqual(self.start()['current'], 'quiz')
        self.save(COMPLETE)
        self.assertEqual(self.start()['current'], 'end')

    def test_single_sco_organization_gets_attempt_limit_from_reference(self):
        controls = '<controlMode choice="false" flow="true" forwardOnly="true"/><limitConditions attemptLimit="1"/>'
        xml = linear_xml().replace(controls, '').replace('<sequencing></sequencing>', '<sequencing IDRef="once"/>')
        xml = xml.replace('<item identifier="quiz" identifierref="r2"></item>', '').replace(
            '<item identifier="end" identifierref="r3"></item>', '')
        for number, name in [(2, 'quiz'), (3, 'end')]:
            xml = xml.replace(f'<resource identifier="r{number}" scormtype="sco" href="{name}.html"/>', '')
        xml = xml.replace('</manifest>', f'<sequencingCollection><sequencing ID="once">{controls}</sequencing></sequencingCollection></manifest>')
        self.upload(xml, 'intro.html')
        self.assertEqual(self.start()['attempt'], {'number': 1, 'limit': 1})
        self.assertTrue(self.save(COMPLETE)['completed'])
        self.assertEqual(self.client.post(self.base + 'launch/', {}, format='json').status_code, 403)

    def test_bounded_free_choice_revisits_unfinished_lessons_within_one_attempt(self):
        self.upload(free_xml(), *ROUTE_FILES)
        first = self.start()
        self.assertTrue(all(item['available'] for item in first['items']))
        self.denied('missing', 'jump')
        self.denied('end', 'continue')
        old = self.nonce
        self.save({**COMPLETE, 'cmi.location': 'first visit'})
        self.start(nonce=old, activity='end', navigation='jump')
        self.assertEqual(self.client.post(self.base + 'launch/', {
            'activity': 'intro', 'navigation': 'previous', 'nonce': old,
        }, format='json').status_code, 403)
        result = self.save(COMPLETE)
        self.assertFalse(result['completed'])
        self.assertEqual(result['navigation']['previous'], 'quiz')
        nav = self.start(nonce=self.nonce, activity='quiz', navigation='previous')
        self.assertEqual(nav['attempt'], {'number': 1, 'limit': 2})
        self.start(nonce=self.nonce, activity='intro', navigation='choice')
        self.assertEqual(self.config['cmi']['cmi.location'], 'first visit')
        self.start(nonce=self.nonce, activity='quiz', navigation='choice')
        self.save(COMPLETE)
        self.assertEqual(self.start()['current'], 'end')
        self.assertTrue(self.save(COMPLETE)['completed'])
        self.denied('intro')
        fresh = self.start()
        self.assertEqual(fresh['attempt']['number'], 2)
        self.assertFalse(any(item['completed'] for item in fresh['items']))

    def test_bounded_choice_cannot_evade_a_retry_or_reopen_exhausted_attempts(self):
        self.upload(free_xml(second=limited(), limit=1), *ROUTE_FILES)
        self.start()
        self.denied('end')
        self.start(nonce=self.nonce, activity='quiz', navigation='choice')
        failed = {**COMPLETE, 'cmi.success_status': 'failed'}
        self.assertEqual(self.save(failed)['navigation']['action'], 'retry')
        self.denied('intro', 'previous')
        self.denied('end', 'jump')
        self.assertEqual(self.start()['attempt']['number'], 2)
        self.assertFalse(self.save(failed)['completed'])
        self.denied('end')
        self.assertEqual(self.client.post(self.base + 'launch/', {}, format='json').status_code, 403)

    def test_bounded_choice_rechecks_chapter_evidence_and_scoped_exit(self):
        xml = chapter_xml(action='disabled', bounded=True).replace('choice="false"', 'choice="true"').replace(
            'forwardOnly="true"', 'forwardOnly="false"')
        self.upload(xml, *ROUTE_FILES)
        self.start()
        self.denied('end')
        self.save({**COMPLETE, 'cmi.score.scaled': '.9'})
        self.start(nonce=self.nonce, activity='end', navigation='jump')
        self.start(nonce=self.nonce, activity='intro', navigation='choice')
        self.save({**COMPLETE, 'cmi.score.scaled': '.1'})
        self.denied('end', 'jump')

    def test_bounded_backward_flow_does_not_grant_direct_choice(self):
        self.upload(linear_xml().replace('forwardOnly="true"', 'forwardOnly="false"'), *ROUTE_FILES)
        self.start()
        self.save(COMPLETE)
        nav = self.start()
        self.assertEqual(nav['previous'], 'intro')
        self.denied('intro')
        self.assertEqual(self.start(nonce=self.nonce, activity='intro', navigation='previous')['current'], 'intro')

    def test_bounded_forward_choice_cannot_skip_a_pending_lesson(self):
        self.upload(linear_xml().replace('choice="false"', 'choice="true"'), *ROUTE_FILES)
        self.start()
        self.denied('quiz')
        self.save(COMPLETE)
        self.denied('end')
        self.start(nonce=self.nonce, activity='quiz', navigation='choice')
        self.denied('intro', 'previous')

    def test_limit_requires_deterministic_bounded_flow(self):
        for xml in [
            linear_xml(limit=0), linear_xml(limit='-1'), linear_xml(limit='1.0'), linear_xml(limit='1001'),
            linear_xml().replace('flow="true"', 'flow="false"'),
            linear_xml().replace('choice="false"', 'choice="sometimes"'),
            linear_xml(first=post_rule('retry')), linear_xml(second=post_rule('previous')),
            linear_xml(root_rules='<randomizationControls selectCount="4" selectionTiming="onEachNewAttempt"/>'),
            sequence_xml(first=limited()), sequence_xml(first=post_rule('exitAll')),
            linear_xml(first=post_rule('exitAll', 'condition="attemptLimitExceeded"')),
            linear_xml().replace('attemptLimit="1"', 'attemptLimit="1" attemptAbsoluteDurationLimit="PT1H"'),
        ]:
            with self.subTest(xml=xml), self.assertRaises(ValidationError):
                inspect_package(bundle(xml, *ROUTE_FILES))

    def test_exit_parent_bubbles_to_rolled_retry_without_erasing_sibling_units(self):
        self.upload(grouped_xml(limited(), quiz=post_rule('exitParent')), *ROUTE_FILES)
        self.start()
        passed = {**COMPLETE, 'cmi.success_status': 'passed'}
        failed = {**COMPLETE, 'cmi.success_status': 'failed', 'cmi.location': 'old'}
        self.save({**passed, 'cmi.location': 'earlier unit'})
        self.start()
        retry = self.save(failed)['navigation']
        self.assertEqual((retry['action'], retry['next']), ('retry', 'quiz'))
        self.denied('end', 'continue')
        self.start()
        self.assertNotIn('cmi.location', self.config['cmi'])
        self.assertEqual(ScormState.objects.get(activity='intro').cmi['cmi.location'], 'earlier unit')
        self.save(passed)
        self.assertEqual(self.start()['current'], 'end')
        final = self.save(failed)
        self.assertFalse(final['completed'])
        self.assertEqual(final['navigation']['action'], 'exitAll')
        self.assertEqual(self.client.post(self.base + 'launch/', {}, format='json').status_code, 403)

    def test_cluster_retry_at_normal_boundary_resets_every_child_and_its_attempt_limit(self):
        self.upload(grouped_xml(limited(), quiz=limited()), *ROUTE_FILES)
        self.start()
        passed = {**COMPLETE, 'cmi.success_status': 'passed'}
        failed = {**COMPLETE, 'cmi.success_status': 'failed'}
        self.save(passed)
        for i in range(2):
            self.assertEqual(self.start()['current'], 'quiz')
            retry = self.save(failed)['navigation']
            self.assertEqual((retry['action'], retry['next']), ('retry', 'quiz'))
            self.start()
            self.save(passed)
            self.assertEqual(self.start()['current'], 'end')
            self.assertEqual(self.config['cmi']['cmi.entry'], 'ab-initio')
            if i == 0:
                retry = self.save(failed)['navigation']
                self.assertEqual((retry['action'], retry['next']), ('retry', 'quiz'))
        self.assertTrue(self.save(passed)['completed'])

    def test_reappearing_unit_remembers_pinned_child_but_not_the_old_attempt(self):
        rule = post_rule('retryAll')
        draw = '<randomizationControls selectionTiming="onEachNewAttempt" selectCount="1"/>'
        xml = linear_xml(first=rule, third=rule, root_rules=draw, limit=3).replace(
            '<item identifier="quiz"', '<item identifier="unit"><item identifier="quiz"',
        ).replace('<sequencing><controlMode choice',
                  '<sequencing><randomizationControls selectionTiming="once" selectCount="1"/></sequencing></item>'
                  '<sequencing><controlMode choice')
        self.upload(xml, *ROUTE_FILES)
        fail = {**COMPLETE, 'cmi.success_status': 'failed'}
        with patch('training.scorm_sequence.SystemRandom.sample', side_effect=[[1], [1], [0], [1]]) as sample:
            self.assertEqual(self.start()['current'], 'end')
            self.save({**fail, 'cmi.location': 'old', 'cmi.session_time': 'PT11S'})
            ScormState.objects.filter(activity='end').update(feedback='Try again')
            self.assertEqual(self.start()['current'], 'intro')
            self.denied('end')
            self.save(fail)
            nav = self.start()
            self.assertEqual((nav['current'], nav['attempt']['number']), ('end', 3))
            self.assertEqual(sample.call_count, 4)
            self.assertNotIn('cmi.location', self.config['cmi'])
            self.assertEqual(self.config['cmi']['cmi.total_time'], 'PT11S')
            self.assertEqual(self.config['cmi']['cmi.comments_from_lms.0.comment'], 'Try again')
            self.assertTrue(self.save({**COMPLETE, 'cmi.success_status': 'passed'})['completed'])

    def test_historical_objectives_keep_scores_but_never_copy_bookmarks_or_unlock_lessons(self):
        xml = linear_xml(second=post_rule('retryAll'), limit=2).replace(
            'forwardOnly="true"', 'forwardOnly="true" useCurrentAttemptObjectiveInfo="false"')
        self.upload(xml, *ROUTE_FILES)
        self.start()
        self.save({**COMPLETE, 'cmi.score.scaled': '.8', 'cmi.location': 'old', 'cmi.success_status': 'passed'})
        self.start()
        self.save({**COMPLETE, 'cmi.score.scaled': '.4', 'cmi.success_status': 'failed'})
        fresh = self.start()
        self.assertEqual(fresh['current'], 'intro')
        self.assertEqual(fresh['rollup']['score_scaled'], .6)
        self.assertEqual(fresh['rollup']['success_status'], 'failed')
        self.assertEqual(fresh['progress'], 0)
        self.assertIsNone(fresh['next'])
        self.assertNotIn('cmi.location', self.config['cmi'])
        self.assertNotIn('cmi.score.scaled', self.config['cmi'])
        self.assertNotIn('old', json.dumps(ScormSession.objects.latest('pk').results))
        self.assertEqual(self.start()['rollup']['score_scaled'], .6)
        self.save({**COMPLETE, 'cmi.score.scaled': '1', 'cmi.success_status': 'passed'})
        self.assertEqual(self.start()['rollup']['score_scaled'], .7)
        passed = self.save({**COMPLETE, 'cmi.score.scaled': '.8', 'cmi.success_status': 'passed'})
        self.assertEqual(passed['navigation']['rollup']['score_scaled'], .9)

    def test_historical_progress_does_not_keep_scores_or_grant_retry_credit(self):
        xml = linear_xml(second=post_rule('retryAll'), limit=2).replace(
            'forwardOnly="true"', 'forwardOnly="true" useCurrentAttemptProgressInfo="false"')
        self.upload(xml, *ROUTE_FILES)
        self.start()
        self.save({**COMPLETE, 'cmi.score.scaled': '.8'})
        self.start()
        self.save({**COMPLETE, 'cmi.success_status': 'failed'})
        fresh = self.start()
        self.assertEqual(fresh['progress'], 66)
        self.assertIsNone(fresh['rollup']['score_scaled'])
        self.assertEqual(fresh['rollup']['success_status'], 'unknown')
        self.assertFalse(fresh['items'][0]['completed'])
        self.denied('quiz', 'continue')
        self.assertFalse(self.save({'cmi.completion_status': 'incomplete'})['completed'])
        self.assertEqual(self.start()['progress'], 33)

    def test_retry_all_charges_root_and_preserves_cumulative_time_and_instructor_feedback(self):
        self.upload(linear_xml(second=post_rule('retryAll'), limit=2), *ROUTE_FILES)
        passed = {**COMPLETE, 'cmi.success_status': 'passed'}
        failed = {**COMPLETE, 'cmi.success_status': 'failed'}
        self.start()
        self.save({**passed, 'cmi.session_time': 'PT11S', 'cmi.location': 'old'})
        ScormState.objects.filter(activity='intro').update(feedback='Run again')
        self.start()
        retry = self.save(failed)['navigation']
        self.assertEqual((retry['action'], retry['next']), ('retry', 'intro'))
        self.denied('quiz', 'continue')
        self.start(nonce=self.nonce, activity='intro', navigation='continue')
        self.assertEqual(self.config['cmi']['cmi.entry'], 'ab-initio')
        self.assertEqual(self.config['cmi']['cmi.total_time'], 'PT11S')
        self.assertEqual(self.config['cmi']['cmi.comments_from_lms.0.comment'], 'Run again')
        self.save(passed)
        self.start()
        self.assertEqual(self.save(failed)['navigation']['action'], 'exitAll')
        self.assertEqual(self.client.post(self.base + 'launch/', {}, format='json').status_code, 403)

    def test_cluster_exit_rules_precede_child_retry_and_do_not_grant_completion(self):
        failed_exit = post_rule('exit').replace('postConditionRule', 'exitConditionRule')
        self.upload(grouped_xml(failed_exit, quiz=limited()), *ROUTE_FILES)
        self.start()
        self.save(COMPLETE)
        self.start()
        failed = self.save({**COMPLETE, 'cmi.success_status': 'failed'})
        self.assertEqual(failed['navigation']['action'], 'exitAll')
        self.assertFalse(failed['completed'])
        self.denied('end')

    def test_cluster_rules_require_valid_scope_limit_and_achievable_outcome(self):
        for xml in [
            grouped_xml(limited('retry', limit=1)), grouped_xml(post_rule('previous')),
            grouped_xml(post_rule('exit')), grouped_xml(post_rule('exitParent').replace('postCondition', 'exitCondition')),
            grouped_xml(limited().replace('condition="satisfied" operator="not"', 'condition="completed"')),
            linear_xml(third=post_rule('retryAll')),
            linear_xml(root_rules=post_rule('exitParent')[12:-13]),
            linear_xml(first=post_rule('exit').replace('postConditionRule', 'exitConditionRule')),
            sequence_xml(post_rule('exitAll')[12:-13]),
        ]:
            with self.subTest(xml=xml), self.assertRaises(ValidationError):
                inspect_package(bundle(xml, *ROUTE_FILES))

    def test_open_preview_stays_incomplete_on_replayed_save_and_relaunch(self):
        self.upload(linear_xml(limit=2), *ROUTE_FILES)
        for _ in range(2):
            self.start()
            self.save(COMPLETE)
        self.start()
        data = {'nonce': self.nonce, 'cmi': COMPLETE, 'sequence': 1, 'terminated': False}
        first = self.client.post(self.base + 'commit/', data, format='json').data
        duplicate = self.client.post(self.base + 'commit/', data, format='json').data
        self.assertEqual(first['navigation'], duplicate['navigation'])
        self.assertEqual(self.start()['rollup']['completion_status'], 'incomplete')
        self.assertTrue(self.save(COMPLETE)['completed'])
        restarted = self.start()
        self.assertEqual(restarted['current'], 'intro')
        self.assertEqual(restarted['attempt'], {'number': 2, 'limit': 2})
        self.assertTrue(all(not item['completed'] for item in restarted['items']))

    def test_bad_history_is_rejected_before_replacing_an_attempt_or_reusing_a_grade(self):
        xml = linear_xml(limit=2).replace('forwardOnly="true"', 'forwardOnly="true" useCurrentAttemptObjectiveInfo="false"')
        self.upload(xml, *ROUTE_FILES)
        self.start()
        self.save({**COMPLETE, 'cmi.location': 'retain'})
        current = ScormSession.objects.get()
        for history in [[], {'intro': []}, {'intro': {'measure': 'NaN'}}, {'intro': {'measure': '2.0'}},
                        {'intro': {'satisfied': 1}}, {'intro': {'progress': 100}}, {'intro': {'location': 'old'}}]:
            with self.subTest(history=history):
                ScormSession.objects.filter(pk=current.pk).update(results={**current.results, '_history': history})
                self.assertEqual(self.client.post(self.base + 'launch/', {}, format='json').status_code, 403)
                self.assertEqual(ScormSession.objects.count(), 1)
                self.assertEqual(ScormState.objects.get().cmi['cmi.location'], 'retain')

    def test_chapter_rule_expansion_is_bounded_before_storage(self):
        xml = chapter_xml()
        condition = '<ruleCondition referencedObjective="gate" condition="objectiveMeasureLessThan" measureThreshold="0.75"/>'
        xml = xml.replace(condition, condition * 16)
        rule = xml.split('<sequencingRules>', 1)[1].split('</sequencingRules>', 1)[0]
        xml = xml.replace(rule, rule * 4)
        item = '<item identifier="quiz" identifierref="r2"></item>'
        def repeated(count):
            return xml.replace(item, ''.join(item.replace('quiz', f'q{i}') for i in range(count)))
        archive, *_ = inspect_package(bundle(repeated(127), *ROUTE_FILES))
        archive.close()
        with self.assertRaises(ValidationError):
            inspect_package(bundle(repeated(128), *ROUTE_FILES))

    def test_malformed_attempt_metadata_is_rejected_before_changing_state(self):
        self.upload(linear_xml(second=limited()), *ROUTE_FILES)
        self.start()
        self.save({**COMPLETE, 'cmi.location': 'retain'})
        current = ScormSession.objects.get()
        for counts in ({'intro': 2}, {'quiz': 3}, {'quiz': False}, {'quiz': '2'}, {'root': 0}):
            with self.subTest(counts=counts):
                ScormSession.objects.filter(pk=current.pk).update(results={**current.results, '_attempts': counts})
                self.assertEqual(self.client.post(self.base + 'launch/', {}, format='json').status_code, 403)
                self.assertEqual(ScormSession.objects.count(), 1)
                self.assertEqual(ScormState.objects.get().cmi['cmi.location'], 'retain')

    def test_attempt_limit_rollup_uses_actual_attempted_children_only(self):
        rule = """<rollupRules><rollupRule childActivitySet="any">
          <rollupConditions><rollupCondition condition="attemptLimitExceeded"/></rollupConditions>
          <rollupAction action="notSatisfied"/>
        </rollupRule></rollupRules>"""
        untouched = '<sequencing><limitConditions attemptLimit="1"/></sequencing>'
        self.upload(linear_xml(first=limited(), third=untouched, root_rules=rule), *ROUTE_FILES)
        self.assertEqual(self.start()['rollup']['success_status'], 'unknown')
        failed = self.save({**COMPLETE, 'cmi.success_status': 'failed'})['navigation']
        self.assertEqual(failed['rollup']['success_status'], 'unknown')
        self.assertEqual(failed['action'], 'retry')
        self.assertEqual(self.start()['attempt']['number'], 2)
        nav = self.save({**COMPLETE, 'cmi.success_status': 'passed'})['navigation']
        self.assertEqual(nav['rollup']['success_status'], 'failed')
        self.assertEqual(self.start()['rollup']['success_status'], 'failed')

    def test_retry_until_limit_condition_is_resolved_per_lesson_attempt(self):
        rule = limited().replace('condition="satisfied"', 'condition="attemptLimitExceeded"')
        self.upload(linear_xml(first=rule), *ROUTE_FILES)
        self.assertEqual(self.start()['attempt']['number'], 1)
        self.assertEqual(self.save(COMPLETE)['navigation']['action'], 'retry')
        self.assertEqual(self.start()['attempt']['number'], 2)
        self.assertEqual(self.save(COMPLETE)['navigation']['next'], 'quiz')
        self.assertEqual(self.start()['current'], 'quiz')

    def test_bounded_rules_cannot_force_an_unconditional_early_exit(self):
        for xml in [
            linear_xml(first=post_rule('exitAll', 'condition="always"')),
            grouped_xml(post_rule('exit', 'condition="always"').replace('postConditionRule', 'exitConditionRule')),
            linear_xml(second=post_rule('exitParent', 'condition="always"')),
        ]:
            with self.subTest(xml=xml), self.assertRaises(ValidationError):
                inspect_package(bundle(xml, *ROUTE_FILES))

    def test_one_sco_with_explicit_attempt_rules_does_not_bypass_the_sequence(self):
        xml = f"""<manifest>
            <metadata><schemaversion>2004</schemaversion></metadata>
            <organizations><organization identifier="root">
              <item identifier="quiz" identifierref="r1">{limited()}</item>
              <sequencing><controlMode choice="false" flow="true" forwardOnly="true"/>
                <limitConditions attemptLimit="1"/></sequencing>
            </organization></organizations>
            <resources><resource identifier="r1" scormtype="sco" href="quiz.html"/></resources>
        </manifest>"""
        self.upload(xml, 'quiz.html')
        self.assertEqual(self.start()['current'], 'quiz')
        failed = self.save({**COMPLETE, 'cmi.success_status': 'failed'})
        self.assertFalse(failed['completed'])
        self.assertEqual(failed['navigation']['action'], 'retry')
        self.assertEqual(self.start()['attempt']['number'], 2)
        self.assertTrue(self.save({**COMPLETE, 'cmi.success_status': 'passed'})['completed'])
        self.assertEqual(self.client.post(self.base + 'launch/', {}, format='json').status_code, 403)
        for broken in [
            xml.replace('<limitConditions attemptLimit="1"/>', ''), xml.replace('2004', '1.2'),
            xml.replace('action="retry"', 'action="unsupported"'),
            xml.replace('identifierref="r1"', 'identifierref="absent"'),
        ]:
            with self.subTest(xml=broken), self.assertRaises(ValidationError):
                inspect_package(bundle(broken, 'quiz.html'))

    def test_incomplete_explicit_exit_can_retry_but_runtime_timeout_seals_last_attempt(self):
        rule = limited().replace('condition="satisfied"', 'condition="completed"')
        self.upload(linear_xml(first=rule), *ROUTE_FILES)
        self.start()
        partial = {'cmi.completion_status': 'incomplete', 'cmi.location': 'halfway'}
        self.save({**partial, 'cmi.exit': 'suspend'})
        self.assertEqual(self.start()['attempt']['number'], 1)
        self.assertEqual(self.config['cmi']['cmi.location'], 'halfway')
        retry = self.save({**partial, 'cmi.exit': 'normal'})
        self.assertEqual(retry['navigation']['action'], 'retry')
        self.assertEqual(self.start()['attempt']['number'], 2)
        # The timer sends a final flush before removing the SCO, with no Terminate.
        response = self.client.post(self.base + 'commit/', {
            'nonce': self.nonce, 'cmi': {**partial, 'cmi.exit': 'time-out'}, 'terminated': False,
        }, format='json')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['navigation']['action'], 'exitAll')
        self.assertFalse(response.data['completed'])
        self.assertEqual(self.client.post(self.base + 'launch/', {}, format='json').status_code, 403)

    def test_explicit_incomplete_exit_without_retry_rule_ends_the_course_attempt(self):
        self.upload(linear_xml(), *ROUTE_FILES)
        self.start()
        result = self.save({'cmi.completion_status': 'incomplete', 'cmi.exit': 'logout'})
        self.assertEqual(result['navigation']['action'], 'exitAll')
        self.assertFalse(result['completed'])
        self.assertEqual(self.client.post(self.base + 'launch/', {}, format='json').status_code, 403)

    def test_impossible_or_ambiguous_remediation_is_rejected_before_publication(self):
        for xml in [
            sequence_xml(first=post_rule('previous')),
            sequence_xml(second=post_rule('retryAll')),
            sequence_xml(second=post_rule('retry', 'condition="always"')),
            sequence_xml(second=post_rule('retry', 'condition="objectiveMeasureLessThan" measureThreshold="2"')),
            sequence_xml(second=post_rule('retry', 'condition="satisfied" referencedObjective="unknown"')),
            sequence_xml(second=post_rule('previous')).replace('flow="true"', 'flow="true" forwardOnly="true"'),
            sequence_xml('<randomizationControls selectCount="2" selectionTiming="once"/>', second=post_rule('previous')),
        ]:
            with self.subTest(xml=xml), self.assertRaises(ValidationError):
                inspect_package(bundle(xml, *ROUTE_FILES))

    def test_sealed_unmanaged_session_loses_ticket_cookie_and_navigation(self):
        self.upload(sequence_xml(), *ROUTE_FILES)
        self.assertFalse(self.package.manifest.get('managed_sequence'))
        response = self.client.post(self.base + 'launch/', {}, format='json')
        self.nonce = response.data['nonce']
        ticket = parse_qs(urlsplit(response.data['url']).query)['ticket'][0]
        path = f'/packages/{self.package.pk}/intro.html'
        with override_settings(ROOT_URLCONF='config.content_urls'):
            self.assertEqual(self.content.get('/launch', {'ticket': ticket}).status_code, 200)
            self.assertEqual(self.content.get(path).status_code, 200)
            ScormSession.objects.update(results={'_ended': True})
            self.assertEqual(self.content.get('/launch', {'ticket': ticket}).status_code, 403)
            self.assertEqual(self.content.get(path).status_code, 403)
        self.denied('quiz', 'jump')
        self.assertEqual(self.start()['current'], 'intro')

    def test_superseded_player_loses_ticket_and_cookie_access_without_changing_the_draw(self):
        controls = '<randomizationControls randomizationTiming="onEachNewAttempt" reorderChildren="true"/>'
        self.upload(sequence_xml(controls), *ROUTE_FILES)
        response = self.client.post(self.base + 'launch/', {}, format='json')
        initial = response.data['navigation']
        ticket = parse_qs(urlsplit(response.data['url']).query)['ticket'][0]
        previous_content = APIClient()
        path = f"/packages/{self.package.pk}/{initial['current']}.html"
        with override_settings(ROOT_URLCONF='config.content_urls'):
            self.assertEqual(previous_content.get('/launch', {'ticket': ticket}).status_code, 200)
            self.assertEqual(previous_content.get(path).status_code, 200)
        self.assertEqual(self.start()['items'], initial['items'])
        with override_settings(ROOT_URLCONF='config.content_urls'):
            self.assertEqual(previous_content.get('/launch', {'ticket': ticket}).status_code, 403)
            self.assertEqual(previous_content.get(path).status_code, 403)
            self.assertEqual(self.content.get(path).status_code, 200)
        for broken in (['obsolete'], ['quiz', 'end'], ['intro', 'quiz', 'quiz'], [None], [], 'end'):
            self.package.scormrun_set.update(activity_ids=broken)
            self.assertEqual(self.client.post(self.base + 'launch/', {}, format='json').status_code, 403)

    def test_control_conflicts_that_could_strand_an_attempt_are_rejected(self):
        ignore = '<sequencing><rollupRules rollupProgressCompletion="false"/></sequencing>'
        for xml in [
            sequence_xml(second=post_rule('retry', 'condition="completed"')),
            sequence_xml(second=post_rule('previous', 'condition="objectiveMeasureLessThan" operator="not" measureThreshold="-1"')),
            sequence_xml(second=post_rule('retry', 'condition="objectiveMeasureGreaterThan" operator="not" measureThreshold="1"')),
            sequence_xml('<rollupRules rollupProgressCompletion="false"/>', first=ignore, second=ignore, third=ignore),
            sequence_xml('<rollupRules/><rollupRules/>'),
            sequence_xml('<randomizationControls selectCount="1" selectionTiming="once"/>', first=ignore),
        ]:
            with self.subTest(xml=xml), self.assertRaises(ValidationError):
                inspect_package(bundle(xml, *ROUTE_FILES))


def post_rule(action, condition='condition="satisfied" operator="not"'):
    return f"""<sequencing><sequencingRules>
      <postConditionRule>
        <ruleConditions><ruleCondition {condition}/></ruleConditions>
        <ruleAction action="{action}"/>
      </postConditionRule>
    </sequencingRules></sequencing>"""

ROUTE_NAMES = ('intro', 'quiz', 'end')
ROUTE_FILES = tuple(f'{name}.html' for name in ROUTE_NAMES)
COMPLETE = {'cmi.completion_status': 'completed'}


def sequence_xml(controls='', *, first='', second='', third=''):
    return f"""<manifest>
    <metadata><schemaversion>2004 4th Edition</schemaversion></metadata>
    <organizations><organization identifier="root">
      <item identifier="intro" identifierref="r1">{first}</item>
      <item identifier="quiz" identifierref="r2">{second}</item>
      <item identifier="end" identifierref="r3">{third}</item>
      <sequencing><controlMode flow="true"/>{controls}</sequencing>
    </organization></organizations>
    <resources>
     <resource identifier="r1" scormtype="sco" href="intro.html"/>
     <resource identifier="r2" scormtype="sco" href="quiz.html"/>
     <resource identifier="r3" scormtype="sco" href="end.html"/>
    </resources></manifest>"""


def stop_rule():
    return """<sequencing><sequencingRules><preConditionRule>
        <ruleConditions><ruleCondition condition="satisfied" operator="not"/></ruleConditions>
        <ruleAction action="stopForwardTraversal"/></preConditionRule></sequencingRules></sequencing>"""


def checkpoint_xml(bounded=True):
    xml = free_xml() if bounded else sequence_xml()
    return xml.replace('<item identifier="intro"', '<item identifier="unit"><item identifier="intro"').replace(
        '<item identifier="end"', stop_rule() + '</item><item identifier="end"')


def mixed_xml(mode):
    return alternative_xml(mode, bounded=True).replace('writeSatisfiedStatus', 'writeNormalizedMeasure', 1).replace(
        'referencedObjective="x" operator="not" condition="satisfied"',
        'referencedObjective="x" condition="objectiveMeasureLessThan" measureThreshold=".75"')


def multiple_writers_xml(*, bounded=False):
    xml = measured_xml(bounded=bounded)
    writer = xml.split('identifierref="r1">', 1)[1].split('</item>', 1)[0]
    return xml.replace('identifierref="r2">', 'identifierref="r2">' + writer)


def optional_chapter(*, bounded=False):
    xml = chapter_xml(action='skip', bounded=bounded).replace('objectiveMeasureLessThan', 'objectiveMeasureGreaterThan')
    xml = xml.replace('</sequencingRules>', '</sequencingRules><rollupRules rollupProgressCompletion="false" '
                      'rollupObjectiveSatisfied="false" objectiveMeasureWeight="0"/>')
    xml = xml.replace('<sequencing><controlMode', '<item identifier="final" identifierref="r4"/><sequencing><controlMode')
    return xml.replace('</resources>', '<resource identifier="r4" scormtype="sco" href="final.html"/></resources>')


def chapter_xml(*, action='disabled', bounded=False):
    xml = measured_xml(bounded=bounded).replace('action="disabled"', f'action="{action}"')
    reader = xml.split('identifierref="r3">', 1)[1].split('</item>', 1)[0]
    xml = xml.replace(reader, '').replace('<item identifier="quiz"', '<item identifier="unit"><item identifier="quiz"')
    xml = xml.replace('identifierref="r3"></item>', 'identifierref="r3"></item>' + reader + '</item>')
    return xml if bounded else xml.replace('forwardOnly="true"', 'forwardOnly="false"')


def measured_xml(*, bounded=False):
    writer = """<sequencing><objectives><primaryObjective>
        <mapInfo targetObjectiveID="entry" writeNormalizedMeasure="true"/>
        </primaryObjective></objectives></sequencing>"""
    reader = """<sequencing><sequencingRules><preConditionRule><ruleConditions>
        <ruleCondition referencedObjective="gate" condition="objectiveMeasureLessThan" measureThreshold="0.75"/>
        </ruleConditions><ruleAction action="disabled"/></preConditionRule></sequencingRules>
        <objectives><objective objectiveID="gate"><mapInfo targetObjectiveID="entry"
        readNormalizedMeasure="true" readSatisfiedStatus="false"/></objective></objectives></sequencing>"""
    if bounded:
        return linear_xml(first=writer, third=reader)
    return sequence_xml(first=writer, third=reader).replace('flow="true"', 'flow="true" forwardOnly="true"')


def optional_xml(*, bounded=False):
    write = """<sequencing><objectives><primaryObjective>
        <mapInfo targetObjectiveID="intro" writeSatisfiedStatus="true"/>
        </primaryObjective></objectives></sequencing>"""
    skip = """<sequencing><sequencingRules><preConditionRule>
        <ruleConditions><ruleCondition referencedObjective="goal" condition="satisfied"/></ruleConditions>
        <ruleAction action="skip"/></preConditionRule></sequencingRules>
        <rollupRules rollupProgressCompletion="false" rollupObjectiveSatisfied="false"/>
        <objectives><objective objectiveID="goal"><mapInfo targetObjectiveID="intro"/></objective></objectives>
        </sequencing>"""
    return (linear_xml if bounded else sequence_xml)(first=write, second=skip)


def alternative_xml(combination, *, bounded=False):
    def writer(name):
        return f"""<sequencing><objectives><primaryObjective>
        <mapInfo targetObjectiveID="{name}" writeSatisfiedStatus="true"/>
        </primaryObjective></objectives></sequencing>"""
    rule = f"""<sequencing><sequencingRules><preConditionRule>
        <ruleConditions conditionCombination="{combination}">
        <ruleCondition referencedObjective="x" operator="not" condition="satisfied"/>
        <ruleCondition referencedObjective="y" operator="not" condition="satisfied"/>
        </ruleConditions><ruleAction action="disabled"/></preConditionRule></sequencingRules>
        <objectives><objective objectiveID="x"><mapInfo targetObjectiveID="first"/></objective>
        <objective objectiveID="y"><mapInfo targetObjectiveID="second"/></objective>
        </objectives></sequencing>"""
    items = {'first': writer('first'), 'second': writer('second'), 'third': rule}
    if bounded:
        return linear_xml(**items)
    return sequence_xml(**items).replace('flow="true"', 'flow="true" forwardOnly="true"')


def linear_xml(first='', second='', third='', *, limit=1, root_rules=''):
    root = f'<limitConditions attemptLimit="{limit}"/>{root_rules}'
    return sequence_xml(root, first=first, second=second, third=third).replace(
        '<controlMode flow="true"/>', '<controlMode choice="false" flow="true" forwardOnly="true"/>',
    )


def free_xml(*, limit=2, **kwargs):
    return linear_xml(limit=limit, **kwargs).replace('choice="false"', 'choice="true"').replace(
        'forwardOnly="true"', 'forwardOnly="false"')


def limited(action='retry', limit=2):
    return post_rule(action).replace('</sequencing>', f'<limitConditions attemptLimit="{limit}"/></sequencing>')


def grouped_xml(group, quiz='', end=''):
    return linear_xml(second=quiz, third=end).replace(
        '<item identifier="quiz"', '<item identifier="unit"><item identifier="quiz"',
    ).replace('<sequencing><controlMode choice', group + '</item><sequencing><controlMode choice')

"""Exercises in a learner package must stay separate from the instructor's exam."""
import json
import tempfile
import unittest
from collections import Counter
from pathlib import Path
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from build_original_library import build, original_papers, read_groups, slug
from import_original_library import exam_payload, final_links


class OriginalLibraryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.path = Path(temp.name)
        build(cls.path)
        cls.exams = json.loads((cls.path / 'exams.json').read_text())
        cls.catalog = json.loads((cls.path / 'catalog.json').read_text())

    def test_course_completion_needs_only_the_lessons(self):
        self.assertEqual(len(self.catalog), 60)
        practice = 0
        for item in self.catalog:
            with ZipFile(self.path / item['file']) as package, ZipFile(self.path / item['source_file']) as studio:
                course = json.loads(studio.read('project.json'))
                self.assertEqual(course['settings']['completion'], 'view')
                self.assertFalse(course['settings']['scored'])
                self.assertIn(json.dumps(course, ensure_ascii=False).replace('<', '\\u003c'),
                              package.read('course-data.js').decode())
                manifest = ET.fromstring(package.read('imsmanifest.xml'))
                self.assertIsNone(manifest.find('.//{*}minNormalizedMeasure'))
                for lesson in course['lessons']:
                    for block in lesson['blocks']:
                        if block['type'] == 'quiz':
                            self.assertFalse(block['data'].get('requireCorrect'))
                            practice += len(block['data']['questions'])
        self.assertEqual(practice, 163)

    def test_finals_use_new_decisions_from_their_own_syllabus(self):
        awareness, workplace, developer = [read_groups(name) for name in ('awareness', 'workplace', 'developer')]
        groups = awareness[:12] + workplace + developer
        self.assertEqual([exam['key'] for exam in self.exams], [slug(g['title']) for g in groups])
        practice = [topic for g in awareness + workplace + developer for topic in g['topics']]
        answers = {topic['action'] for topic in practice}
        prompts = set()
        for exam in self.exams:
            self.assertNotIn('course_key', exam)
            self.assertFalse(exam['published'])
            self.assertEqual(exam['pass_score'], 80)
            self.assertEqual(len(exam['questions']), 5)
            payload = exam_payload(exam, [], None)
            self.assertTrue(payload['shuffle_questions'] and payload['shuffle_options'])
            self.assertNotIn('course', payload)
            self.assertEqual(payload['questions'], exam['questions'])
            for pos, question in enumerate(payload['questions']):
                prompt = question['description']
                self.assertFalse(any(t['scenario'] in prompt for t in practice), prompt)
                self.assertNotIn(prompt, prompts)
                prompts.add(prompt)
                self.assertEqual(question['position'], pos)
                self.assertEqual(question['points'], 20)
                self.assertEqual(question['type'], 'single')
                self.assertTrue(question['explanation'].strip())
                self.assertEqual(len(set(question['options'])), 3)
                correct, = question['solution']
                self.assertIn(correct, range(3))
                self.assertNotIn(question['options'][correct], answers)
        self.assertEqual(len(prompts), 100)

    def test_syllabus_drift_fails_instead_of_filling_with_unrelated_questions(self):
        groups = read_groups('awareness')[:12] + read_groups('workplace') + read_groups('developer')
        groups[0]['topics'] = groups[1]['topics']
        with self.assertRaisesRegex(ValueError, 'device-security'):
            original_papers(groups)
        with self.assertRaisesRegex(ValueError, 'Exam groups'):
            original_papers(groups[1:])

    def test_linked_import_matches_only_the_seventeen_individual_course_keys(self):
        keys = final_links(self.catalog, self.exams, {'link_finals': True}, True)
        self.assertEqual(len(keys), 17)
        courses = [{'key': item['key'], 'id': i} for i, item in enumerate(self.catalog, 11)]
        standalone = set()
        for exam in self.exams:
            data = exam_payload(exam, courses, None, link=exam['key'] in keys)
            self.assertEqual(data['questions'], exam['questions'])
            self.assertFalse(data['published'])
            if exam['key'] in keys:
                self.assertEqual(data['audience'], 'course')
                self.assertTrue(data['release_after_completion'])
                self.assertEqual(data['courses'], [next(c['id'] for c in courses if c['key'] == exam['key'])])
                self.assertNotIn('course', data)
            else:
                standalone.add(exam['key'])
                self.assertNotIn('courses', data)
                self.assertNotIn('release_after_completion', data)
        self.assertEqual(standalone, {'git-and-delivery-security', 'api-security', 'web-application-security'})

    def test_legacy_records_stay_unlinked_and_import_mode_cannot_change(self):
        self.assertFalse(final_links(self.catalog, self.exams, {}, False))
        for record, mode in [({}, True), ({'link_finals': False}, True), ({'link_finals': True}, False)]:
            with self.assertRaisesRegex(SystemExit, 'link-finals'):
                final_links(self.catalog, self.exams, record, mode)
        for catalog, exams in [(self.catalog[1:], self.exams), (self.catalog * 2, self.exams),
                               (self.catalog, self.exams * 2)]:
            with self.assertRaises(SystemExit):
                final_links(catalog, exams, {'link_finals': True}, True)

    def test_blind_position_or_length_strategies_cannot_pass(self):
        for exam in self.exams:
            positions = Counter(q['solution'][0] for q in exam['questions'])
            for metric in (len, lambda s: len(s.split())):
                shortest = middle = longest = 0
                for question in exam['questions']:
                    correct, = question['solution']
                    lengths = list(map(metric, question['options']))
                    longest += lengths[correct] == max(lengths)
                    middle += lengths[correct] == sorted(lengths)[1]
                    shortest += lengths[correct] == min(lengths)
                self.assertLess(max(shortest, middle, longest), 4, exam['key'])
            self.assertEqual(sorted(positions.values()), [1, 2, 2], exam['key'])

    def test_external_collection_retains_its_scoring_and_linkage(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            source = path / 'external.txt'
            source.write_text(''.join(
                f'@ Sample {i} | Training\nTask | Scenario | Choice | Reason | Other | Third\n'
                for i in range(16)
            ))
            references = path / 'references.json'
            references.write_text('{"Training": {}}')
            build(path, 'operations', source, references)
            exams = json.loads((path / 'exams.json').read_text())
            self.assertEqual(len(exams), 17)
            self.assertEqual(exams[-1]['course_key'], 'existing-teams')
            self.assertEqual(exams[0]['course_key'], 'sample-0')
            self.assertEqual(exams[0]['questions'][0]['points'], 100)
            with self.assertRaisesRegex(SystemExit, 'original'):
                final_links([], exams, {'link_finals': True}, True)
            payload = exam_payload(exams[0], [{'key': 'sample-0', 'id': 37}], None)
            self.assertEqual(payload['course'], 37)
            self.assertNotIn('explanation', payload['questions'][0])
            self.assertEqual(exam_payload(exams[-1], [], 86)['course'], 86)
            with ZipFile(path / 'sample-0-source.zip') as studio:
                settings = json.loads(studio.read('project.json'))['settings']
                self.assertEqual(settings['completion'], 'quiz')
                self.assertTrue(settings['scored'])
            with ZipFile(path / 'sample-0-scorm2004.zip') as package:
                manifest = ET.fromstring(package.read('imsmanifest.xml'))
                self.assertEqual(manifest.findtext('.//{*}minNormalizedMeasure'), '0.80')

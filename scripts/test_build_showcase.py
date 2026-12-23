"""Check the portable activities and the existing library use their own grading rules."""
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from zipfile import ZipFile

from build_original_library import scorm_archive
from build_showcase import build


class ShowcaseArchiveTests(unittest.TestCase):
    def test_every_language_is_reproducible_and_self_contained(self):
        titles = {'en': 'A & B', 'zh-TW': '比對 <兩份> 文件', 'es': '¿Qué cambió?'}
        course = {'slug': 'sample', 'cover': 'ai-literacy', 'title': titles}
        data = {'cases': [course], 'player': 'const Scenario = {}'}
        with tempfile.TemporaryDirectory() as directory:
            first, second = Path(directory) / 'first', Path(directory) / 'second'
            build(first, data)
            build(second, data)
            self.assertEqual(len(list(first.iterdir())), len(titles))
            for locale, title in titles.items():
                name = f'sample-{locale}.zip'
                with self.subTest(locale=locale), ZipFile(first / name) as archive:
                    self.assertEqual((first / name).read_bytes(), (second / name).read_bytes())
                    self.assertIsNone(archive.testzip())
                    manifest = ET.fromstring(archive.read('imsmanifest.xml'))
                    self.assertEqual(manifest.findtext('.//{*}title'), title)
                    self.assertEqual(manifest.findtext('.//{*}minNormalizedMeasure'), '0.75')
                    resources = manifest.findall('.//{*}resource')
                    self.assertEqual(len(resources), 1)
                    self.assertEqual(resources[0].get('href'), 'index.html')
                    files = {node.get('href') for node in resources[0].findall('{*}file')}
                    self.assertEqual(files, {'index.html', 'course.js', 'player.js', 'player.css',
                                             'launch.js', 'cover.svg', 'LICENSE.txt'})
                    self.assertTrue(files.issubset(archive.namelist()))
                    self.assertIn(f'lang="{locale}"', archive.read('index.html').decode())
                    self.assertIn('imscp_v1p1.xsd', archive.namelist())

    def test_original_library_keeps_its_eighty_percent_threshold(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'original.zip'
            scorm_archive(path, {'id': 'original', 'title': 'Original', 'lessons': []},
                          {'index.html': '<main>Lesson</main>'})
            with ZipFile(path) as archive:
                manifest = ET.fromstring(archive.read('imsmanifest.xml'))
                self.assertEqual(manifest.findtext('.//{*}minNormalizedMeasure'), '0.80')

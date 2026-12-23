import json
import unittest

from scripts.check_upstream_audit import MANIFEST, render


class ReportTests(unittest.TestCase):
    def test_outstanding_work_is_derived_from_the_inventory(self):
        data = json.loads(MANIFEST.read_text())
        for feature in data['features']:
            feature['status'] = 'implemented'
        full = render(data)
        self.assertIn('All inventoried groups have implementation evidence.', full)
        self.assertNotIn('## Remaining implementation work', full)
        self.assertNotIn('still lacks programming', full)
        for feature in data['features'][:2]:
            feature['status'] = 'partial'
        section = render(data).split('## Remaining implementation work')[1].split('## ')[0]
        for feature in data['features'][:2]:
            self.assertIn(f"[{feature['id']}](#{feature['id'].lower()})", section)
        self.assertNotIn(data['features'][2]['id'], section)

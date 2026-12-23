"""The release gate must not hide unrelated, stale or incomplete audit results."""
import unittest

from pillow_backport import require_only_backport


class BackportTests(unittest.TestCase):
    def test_audit_requires_exact_affected_version_and_no_available_fix(self):
        issue = {'id': 'CVE-2026-137940', 'fix_versions': []}
        item = {'name': 'pillow', 'version': '13.0.0', 'vulns': [issue]}
        require_only_backport([item], {'pillow': '13.0.0'})
        for bad in ([], [item, item], [dict(item, version='13.1.0')], [dict(item, vulns=[issue, issue])],
                    [dict(item, vulns=[dict(issue, fix_versions=['13.0.1'])])],
                    [dict(item, vulns=[dict(issue, id='another')])], [dict(item, skip_reason='skipped')]):
            with self.subTest(bad=bad), self.assertRaises(SystemExit):
                require_only_backport(bad, {'pillow': '13.0.0'})
        with self.assertRaises(SystemExit):
            require_only_backport([item], {'pillow': '13.0.0', 'another': '1.1'})

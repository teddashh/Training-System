"""Only local metadata fixtures. No interpreter or service is invoked."""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from worker.check_profile import ProfileError, check, read_json


class ProfileTests(unittest.TestCase):
    def setUp(self):
        self.config = {
            'enable_network': False, 'allow_enable_network': False, 'max_cpu_time_limit': 5,
            'max_wall_time_limit': 7, 'max_memory_limit': 262144, 'max_max_file_size': 64,
            'max_max_processes_and_or_threads': 32, 'max_number_of_runs': 1,
        }
        self.inventory = [{'id': 717, 'name': 'Scilab (synthetic)'}, {'id': 808, 'name': 'R (synthetic)'}]
        self.mapping = {'scilab': 717, 'r': 808}

    def test_audits_only_operator_mappings(self):
        check(self.inventory, self.config, self.mapping)
        check(self.inventory, self.config, {'r': 808})
        for mapping in ({'scilab': 808}, {'scilab': 801}, {}, {'r': True}, {'unknown': 808}, {'r': 808, 'c': 808}):
            with self.assertRaises(ProfileError):
                check(self.inventory, self.config, mapping)
        with self.assertRaises(ProfileError):
            check(self.inventory * 2, self.config, self.mapping)

    def test_reject_missing_constraints_and_unsafe_capability_defaults(self):
        for config in ({}, {'enable_network': True}, {'max_memory_limit': 256000}, {'allow_enable_network': 0},
                       {'max_cpu_time_limit': '5'}, {'max_wall_time_limit': float('nan')}):
            with self.assertRaises(ProfileError):
                check(self.inventory, self.config | config if config else {}, self.mapping)

    def test_metadata_files_are_strict_bounded_json(self):
        with TemporaryDirectory() as root:
            path = Path(root) / 'fixture.json'
            path.write_text(json.dumps(self.config))
            self.assertEqual(read_json(path), self.config)
            for invalid in ('{"r":5, "r":6}', ' ' * 524288 + '{}', '[!'):
                path.write_text(invalid)
                with self.assertRaises(ProfileError):
                    read_json(path)

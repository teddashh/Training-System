import unittest

from .bank_yaml import dump_questions, load_questions


class BankYamlTests(unittest.TestCase):
    def test_yaksh_documents_literal_indentation_and_compact_sequences(self):
        data = """---
summary: |-
  Delivery
description: |
  甲
  - literal
  ---
testcase:
- test_case_type: |-
    mcqtestcase
  options: |-
    A # literal
  correct: true
- options: 'I''m B'
  correct: false
files:
- - photo.png
  - false
tags: [one, 'two, three', "four"]
points: 2.0
...
---
type: integer # trailing comment
testcase:
- correct: -1
"""
        first, second = load_questions(data.encode())
        self.assertEqual(first['description'], '甲\n- literal\n---\n')
        self.assertEqual(first['testcase'][1], {'options': "I'm B", 'correct': False})
        self.assertEqual(first['testcase'][0]['options'], 'A # literal')
        self.assertEqual(first['files'], [['photo.png', False]])
        self.assertEqual(first['tags'], ['one', 'two, three', 'four'])
        self.assertEqual(second['testcase'][0]['correct'], -1)
        self.assertEqual(second['type'], 'integer')

    def test_literal_spacing_and_non_bmp_are_lossless(self):
        records = load_questions(b'solution: |-\n  A\n   \n  B\n')
        self.assertEqual(records[0]['solution'], 'A\n \nB')
        self.assertIn('中文 🥼'.encode(), dump_questions([{'description': '中文 🥼'}]))

    def test_round_trip_rich_text_metadata_and_question_list(self):
        values = [{'description': '  Lines\n\n# marker\n— 已完成\n', 'type': 'single',
                   'tags': ['true', '1', 'A: B', '100%'], 'archived': False, 'points': 5,
                   'options': ['a', 'b'], 'solution': [1], 'answer_matching': []}]
        encoded = dump_questions(values)
        self.assertTrue(encoded.startswith(b'---\n'))
        self.assertEqual(load_questions(encoded), values)
        self.assertEqual(load_questions(b'- type: essay\n  description: >-\n    First\n    second\n'),
                         [{'type': 'essay', 'description': 'First second'}])

    def test_rejects_tags_aliases_duplicates_directives_deep_nesting_and_truncation(self):
        for doc in ['x: !!python/object/apply:os.system [x]', 'a: &copy text\nb: *copy',
                    'x: 1\nx: 2', '<<: properties', 'x: *ref', 'x: !!binary AAA=',
                    'x: [1, [2,', 'x: "bad', 'x:\n\t- bad', '---\n---\na: 1',
                    'x: "a\\u0000b"', 'x: [!tag]', 'a: 1\n b: 2', '- true', 'x: ' + '[' * 80 + ']' * 80,
                    'x: |\n  valid\n alias', '---\nx: 1\n' * 201]:
            with self.subTest(doc=doc[:30]), self.assertRaises(ValueError):
                load_questions(doc.encode())

    def test_flow_width_is_bounded_and_folding_preserves_indented_lines(self):
        with self.assertRaises(ValueError):
            load_questions(b'tags: [' + b'1,' * 201 + b']')
        data = b'description: >-\n  First\n  paragraph.\n\n  Second.\n    Code\n\n  Last.\n'
        self.assertEqual(load_questions(data)[0]['description'], 'First paragraph.\nSecond.\n  Code\n\nLast.')

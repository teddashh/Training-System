from typing import ClassVar

from django.test import TestCase
from rest_framework.exceptions import ValidationError

from .bank_exchange import _question, _yaksh
from .duplication import duplicate_exam
from .models import Exam, User
from .serializers import BankQuestionSerializer, QuestionSerializer
from .services import pool_members, question_points, question_snapshot
from .version_snapshots import exam_snapshot_v1


class PartialCreditTests(TestCase):
    data: ClassVar = {
        'type': 'multiple', 'description': 'Select the three controls', 'options': ['A', 'B', 'C', 'D'],
        'solution': [0, 2, 3], 'points': 2.5, 'partial_grading': True,
    }

    def test_award_distinct_correct_less_incorrect_without_changing_legacy_attempts(self):
        q = self.data
        for answer, credit in [
            ([], 0), ([0], 0.83), ([0, 0], 0.83), (['2', 3], 1.67),
            ([0, 1, 2], 0.83), ([0, 1], 0), ([1], 0), ([3, 0, 2], 2.5),
        ]:
            self.assertEqual(question_points(q, answer), credit)
        self.assertEqual(question_points(dict(q, points=0.03, solution=[0, 2]), [2]), 0.02)
        self.assertEqual(question_points(dict(q, partial_grading=False), [0]), 0)
        self.assertEqual(question_points(q, [0], {'points': 1.17}), 1.17)

    def test_bank_and_exam_require_bounded_finite_hundredths(self):
        for cls in (QuestionSerializer, BankQuestionSerializer):
            for value in (0, True, -1, 'NaN', 'Infinity', '1.001', 0.009, 1e35):
                with self.subTest(cls=cls, value=value):
                    self.assertFalse(cls(data=dict(self.data, points=value)).is_valid())
            serializer = cls(data=dict(self.data, points='0.25'))
            self.assertTrue(serializer.is_valid(), serializer.errors)
            self.assertEqual(serializer.validated_data['points'], 0.25)
            wrong = cls(data=dict(self.data, type='single', solution=[0]))
            self.assertFalse(wrong.is_valid())

    def test_pool_versions_and_frozen_copies_preserve_scoring_policy(self):
        author = User.objects.create_user('trainer', role='instructor')
        rule = {'name': 'A', 'points': 0.25, 'count': 1}
        exam = Exam.objects.create(owner=author, title='Controls', question_pools=[rule])
        serializer = QuestionSerializer(data=dict(self.data, pool='A'))
        self.assertTrue(serializer.is_valid(), serializer.errors)
        q = serializer.save(exam=exam)
        frozen = question_snapshot(exam)[0]
        self.assertEqual(question_points(frozen, [0]), 0.08)
        self.assertTrue(exam_snapshot_v1(exam)['questions'][0]['partial_grading'])
        copied = duplicate_exam(exam, author)
        self.assertTrue(copied.questions.get().partial_grading)
        self.assertEqual(copied.questions.get().points, 2.5)
        q.partial_grading = False
        q.save()
        self.assertEqual(question_points(question_snapshot(exam)[0], [0]), 0)
        self.assertEqual(question_points(frozen, [0]), 0.08)
        for points in [0.001, 1000.01, True, '2.5']:
            with self.assertRaises(ValidationError):
                pool_members([dict(rule, points=points)], ['A'], None)

    def test_exchange_preserves_fractions_and_blocks_lossy_export(self):
        question = dict(self.data, partial_grading=False)
        self.assertEqual(_question(_yaksh(question))['points'], 2.5)
        with self.assertRaises(ValidationError):
            _yaksh(self.data)

from django.test import TestCase

from .models import Course, Exam, User
from .versioning import capture_course_version, capture_exam_version, history_metadata


class HistoryMetadataTests(TestCase):
    def test_history_preserves_order_attribution_and_missing_actors_for_both_types(self):
        owner = User.objects.create_user("manager", role="admin", display_name="Manager")
        editor = User.objects.create_user("editor")
        for model, capture in ((Course, capture_course_version), (Exam, capture_exam_version)):
            item = model.objects.create(owner=owner, title="Original")
            rows = []
            for title, actor in (("Original", None), ("Edited", editor), ("Final", owner)):
                item.title = title
                item.save()
                rows.append(capture(item, actor))
            with self.assertNumQueries(1):
                result = history_metadata(item)
            self.assertEqual(result, [
                {"number": row.number, "created_at": row.created_at.isoformat(), "actor": name,
                 "baseline": row.baseline, "content_hash": row.content_hash}
                for row, name in zip(reversed(rows), ("Manager", "editor", None), strict=True)
            ])

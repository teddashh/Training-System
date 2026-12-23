import json
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from rest_framework.exceptions import ValidationError

from training.access import has_exams
from training.bank_exchange import MAX_UPLOAD, convert_question, prepare_questions
from training.bank_yaml import MAX_TEXT
from training.models import Exam, Question, User
from training.serializers import QuestionSerializer
from training.services import audit


class Command(BaseCommand):
    help = "Import reviewed Yaksh JSON, question YAML or ZIP into a draft exam (atomic)."

    def add_arguments(self, parser):
        parser.add_argument("file")
        parser.add_argument("--owner", required=True)
        parser.add_argument("--title", required=True)
        parser.add_argument("--style", choices=["internal", "standard"], default="internal")

    @transaction.atomic
    def handle(self, *args, **options):
        owner = User.objects.filter(
            username=options["owner"], is_active=True
        ).first()
        if not owner or not has_exams(owner):
            raise CommandError(
                "Owner must be an active username with exam authoring access."
            )
        file = Path(options["file"])
        try:
            if file.suffix.lower() in (".yaml", ".yml", ".zip"):
                with file.open("rb") as stream:
                    rows = prepare_questions(stream.read(MAX_UPLOAD + 1), file.name, owner, preview=False)
                fields = set(QuestionSerializer.Meta.fields) - {"id", "position"}
                questions = [{key: value for key, value in row.items() if key in fields} for row in rows]
            else:
                if file.stat().st_size > MAX_TEXT:
                    raise CommandError("Import exceeds 2 MB.")
                records = json.loads(file.read_text())
                if not isinstance(records, list) or not 1 <= len(records) <= 200:
                    raise ValueError("Expected 1–200 questions.")
                questions = [convert_question(row) for row in records]
        except (OSError, ValueError, TypeError, AttributeError, OverflowError, KeyError, ValidationError) as exc:
            raise CommandError(f"Import rejected without writing data: {exc}") from exc
        exam = Exam.objects.create(title=options["title"], owner=owner, published=False, style=options["style"])
        for index, question in enumerate(questions):
            Question.objects.create(exam=exam, position=index, **question)
        audit(owner, "yaksh.imported", exam.id, {"questions": len(questions)})
        self.stdout.write(
            f"Imported {len(questions)} questions into draft exam {exam.id}."
        )

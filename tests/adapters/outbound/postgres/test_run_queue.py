"""What runs of both kinds have in common."""

from uuid import UUID

from translate_pdf_api.adapters.outbound.postgres.extraction_rows import (
    extraction_options_to_json,
)
from translate_pdf_api.adapters.outbound.postgres.run_queue import (
    cancel_run,
    check_active_runs,
    list_run_ids,
    queue_run,
    run_events,
    run_status,
    take_turn,
)
from translate_pdf_api.domain.errors import ApplicationError, ProblemCode
from translate_pdf_api.domain.run import RunKind, RunStatus
from translate_pdf_api.domain.text_extraction import TextExtractionOptions

from ....support.database import DatabaseTestCase

_OPTIONS = extraction_options_to_json(TextExtractionOptions("eng"))


class RunQueueTest(DatabaseTestCase):
    """A user with a file."""

    def setUp(self) -> None:
        """Store the file."""
        super().setUp()
        self.user_id = self.new_user().id
        self.file_id = self.new_file(self.user_id).id

    def _queue(self, kind: RunKind) -> tuple[UUID, bool]:
        with self.database.transaction() as cursor:
            return queue_run(cursor, self.user_id, self.file_id, kind, _OPTIONS, {}, 2)

    def test_kinds_are_apart(self) -> None:
        """Equal options of another kind are other work, which has its own list."""
        queued = {kind: self._queue(kind)[0] for kind in RunKind}

        self.assertEqual(len(set(queued.values())), 2)
        for kind, run_id in queued.items():
            with self.subTest(kind=kind):
                self.assertEqual(self._queue(kind), (run_id, False))
                with self.database.transaction() as cursor:
                    self.assertEqual(
                        list_run_ids(cursor, self.user_id, kind, None, 10, None),
                        [run_id],
                    )
                    self.assertEqual(
                        run_status(cursor, self.user_id, run_id, kind),
                        RunStatus.QUEUED,
                    )

    def test_another_kind_is_not_found(self) -> None:
        """Whatever is asked of it, and it stays as it was."""
        run_id, _ = self._queue(RunKind.TEXT_EXTRACTION)
        kind = RunKind.TRANSLATION

        with self.database.transaction() as cursor:
            for call in (run_status, cancel_run):
                with self.subTest(call=call.__name__):
                    with self.assertRaises(ApplicationError) as caught:
                        call(cursor, self.user_id, run_id, kind)
                    self.assertEqual(caught.exception.code, ProblemCode.NOT_FOUND)
            with self.assertRaises(ApplicationError) as caught:
                run_events(cursor, self.user_id, run_id, kind, 0, 10)
            self.assertEqual(caught.exception.code, ProblemCode.NOT_FOUND)
        self.assertEqual(self.value("SELECT status FROM api.runs"), "queued")

    def test_limit_of_both_kinds(self) -> None:
        """They share it."""
        for kind in RunKind:
            self._queue(kind)

        with self.database.transaction() as cursor:
            take_turn(cursor, self.user_id)
            check_active_runs(cursor, self.user_id, 3)
            with self.assertRaises(ApplicationError) as caught:
                check_active_runs(cursor, self.user_id, 2)
        self.assertEqual(caught.exception.code, ProblemCode.TOO_MANY_ACTIVE_RUNS)

"""Runs and events, as their owner sees them."""

from uuid import UUID, uuid7

from translate_pdf_api.adapters.outbound.postgres.execution_store import (
    PostgresExecutionStore,
)
from translate_pdf_api.adapters.outbound.postgres.run_store import PostgresRunStore
from translate_pdf_api.application.ports import (
    Claim,
    EditableRun,
    EventSource,
    FinishedResult,
    RunStore,
)
from translate_pdf_api.domain.errors import ApplicationError, ProblemCode
from translate_pdf_api.domain.file import StorageQuota
from translate_pdf_api.domain.run import (
    EventDetails,
    Run,
    RunError,
    RunEventType,
    RunOptions,
    RunStatus,
    RunStepName,
    StepStatus,
)

from ....support.database import DatabaseTestCase
from ....support.factories import llm_settings
from ....support.models import ModelTestCase

_OPTIONS = RunOptions("eng", "es-MX")
_QUOTA = StorageQuota(1024 * 1024)


class RunStoreTestCase(DatabaseTestCase):
    """A user with a file."""

    def setUp(self) -> None:
        """Create the stores."""
        super().setUp()
        self.user_id = self.new_user().id
        self.file_id = self.new_file(self.user_id).id
        self.store = PostgresRunStore(self.database)
        self.executions = PostgresExecutionStore(self.database)
        self.settings = llm_settings()

    def create(
        self, options: RunOptions = _OPTIONS, max_active: int = 3
    ) -> tuple[Run, bool]:
        """Queue a run of the file."""
        return self.store.create_run(
            self.user_id, self.file_id, options, self.settings, max_active
        )

    def claim(self, run: Run) -> Claim:
        """Start a run."""
        claim = self.executions.claim(run.id)
        if not isinstance(claim, Claim):
            self.fail("Not queued")
        return claim

    def assert_refused(self, code: ProblemCode, call: object, *values: object) -> None:
        """Check that a call raises with a code."""
        if not callable(call):
            self.fail("Not a call")
        with self.assertRaises(ApplicationError) as caught:
            call(*values)
        self.assertEqual(caught.exception.code, code)


class CreateRunTest(RunStoreTestCase):
    """Queuing."""

    def test_new_run(self) -> None:
        """Queued, with its first event."""
        run, is_new = self.create()

        self.assertTrue(is_new)
        self.assertEqual(
            (run.file_id, run.status, run.options, run.llm),
            (self.file_id, RunStatus.QUEUED, _OPTIONS, self.settings),
        )
        self.assertEqual(
            (run.cache_hit, run.error, run.started_at, run.finished_at),
            (None, None, None, None),
        )
        self.assertEqual(
            [step.status for step in run.steps], [StepStatus.PENDING] * 3
        )
        events = self.store.list_events(self.user_id, run.id, 0, 10)
        self.assertEqual(
            [(event.sequence, event.details.type) for event in events],
            [(1, RunEventType.RUN_QUEUED)],
        )

    def test_same_run_again(self) -> None:
        """The unfinished one is returned."""
        run, _ = self.create()

        self.assertEqual(self.create(), (run, False))

    def test_different_or_uncached_runs(self) -> None:
        """Other options, or no cache, start a new one."""
        self.create()

        self.assertTrue(self.create(RunOptions("eng", "fra"))[1])
        self.assertTrue(self.create(RunOptions("eng", "es-MX", no_cache=True))[1])

    def test_canceled_run_is_not_reused(self) -> None:
        """A run that is stopping does not count."""
        run, _ = self.create()
        self.claim(run)
        self.store.request_cancel(self.user_id, run.id)

        self.assertTrue(self.create()[1])

    def test_too_many(self) -> None:
        """Finished ones don't count."""
        run, _ = self.create(max_active=1)
        other = RunOptions("eng", "fra")

        self.assert_refused(
            ProblemCode.TOO_MANY_ACTIVE_RUNS, self.create, other, 1
        )
        self.store.request_cancel(self.user_id, run.id)

        self.assertTrue(self.create(other, 1)[1])

    def test_file_of_someone_else(self) -> None:
        """Not found."""
        self.assert_refused(
            ProblemCode.NOT_FOUND,
            self.store.create_run,
            self.new_user().id,
            self.file_id,
            _OPTIONS,
            self.settings,
            3,
        )


class OtherUsersRunsTest(RunStoreTestCase):
    """One user's runs change nothing for another."""

    def setUp(self) -> None:
        """A second user with a run of their own."""
        super().setUp()
        self.other_id = self.new_user().id
        self.theirs = self.new_run(self.other_id, b"%PDF-theirs")

    def test_the_limit_counts_only_your_own(self) -> None:
        """Others' unfinished runs leave yours free."""
        self.assertTrue(self.create(max_active=1)[1])

    def test_their_file_looks_like_no_file(self) -> None:
        """Even at your limit, where one of your own would be refused otherwise."""
        self.create(max_active=1)

        self.assert_refused(
            ProblemCode.NOT_FOUND,
            self.store.create_run,
            self.user_id,
            self.theirs.file_id,
            _OPTIONS,
            self.settings,
            1,
        )

    def test_pages_hold_only_your_runs(self) -> None:
        """Newer runs of others take no place on a page."""
        mine, _ = self.create()
        self.new_run(self.other_id, b"%PDF-newer")

        self.assertEqual(self.store.list_runs(self.user_id, None, 1, None), [mine])

    def test_their_finished_run_looks_like_no_run(self) -> None:
        """Canceling doesn't tell that it has ended."""
        self.store.request_cancel(self.other_id, self.theirs.id)

        self.assert_refused(
            ProblemCode.NOT_FOUND,
            self.store.request_cancel,
            self.user_id,
            self.theirs.id,
        )


class ReadRunTest(RunStoreTestCase):
    """Runs, events and their steps."""

    def test_list(self) -> None:
        """Newest first, by file and cursor."""
        first, _ = self.create()
        second, _ = self.create(RunOptions("eng", "fra"))
        other = self.new_run(self.user_id, b"%PDF-other")

        listed = self.store.list_runs(self.user_id, None, 10, None)
        self.assertEqual(
            [run.id for run in listed], [other.id, second.id, first.id]
        )
        by_file = self.store.list_runs(self.user_id, self.file_id, 1, None)
        self.assertEqual(by_file, [second])
        self.assertEqual(
            self.store.list_runs(self.user_id, self.file_id, 10, second.id), [first]
        )
        self.assertEqual(self.store.list_runs(self.new_user().id, None, 10, None), [])

    def test_others_are_not_found(self) -> None:
        """Every read and write."""
        run, _ = self.create()
        other = self.new_user().id
        for call, values in (
            (self.store.get_run, (other, run.id)),
            (self.store.has_finished, (other, run.id)),
            (self.store.request_cancel, (other, run.id)),
            (self.store.list_events, (other, run.id, 0, 10)),
            (self.store.get_result, (other, run.id)),
            (self.store.get_run, (self.user_id, uuid7())),
        ):
            with self.subTest(call=call.__name__):
                self.assert_refused(ProblemCode.NOT_FOUND, call, *values)

    def test_has_finished(self) -> None:
        """Only once it has ended."""
        run, _ = self.create()
        self.assertFalse(self.store.has_finished(self.user_id, run.id))
        claim = self.claim(run)
        self.assertFalse(self.store.has_finished(self.user_id, run.id))

        self.executions.fail(claim, RunError.TIMED_OUT)

        self.assertTrue(self.store.has_finished(self.user_id, run.id))

    def test_events_after_a_sequence(self) -> None:
        """In order and limited."""
        run, _ = self.create()
        claim = self.claim(run)
        self.executions.add_event(claim, EventDetails(RunEventType.CACHE_HIT))

        events = self.store.list_events(self.user_id, run.id, 1, 1)

        self.assertEqual([event.sequence for event in events], [2])
        self.assertEqual(events[0].run_id, run.id)

    def test_progress_of_the_last_attempt(self) -> None:
        """Steps of an attempt that was replaced don't count."""
        run, _ = self.create()
        claim = self.claim(run)
        self.executions.add_event(
            claim, EventDetails(RunEventType.STEP_COMPLETED, RunStepName.OCR)
        )
        self.executions.release(claim)
        claim = self.claim(run)
        self.executions.add_event(
            claim,
            EventDetails(
                RunEventType.STEP_STARTED, RunStepName.TRANSLATION, total_pages=2
            ),
        )

        steps = self.store.get_run(self.user_id, run.id).steps

        self.assertEqual(
            [(step.status, step.total_pages) for step in steps],
            [
                (StepStatus.PENDING, None),
                (StepStatus.RUNNING, 2),
                (StepStatus.PENDING, None),
            ],
        )

    def test_cache_hit_and_failure(self) -> None:
        """A full hit completes every step, and errors are read."""
        run, _ = self.create()
        claim = self.claim(run)
        self.executions.add_event(
            claim,
            EventDetails(
                RunEventType.CACHE_HIT,
                completed_pages=2,
                cached_pages=2,
                total_pages=2,
            ),
        )
        self.executions.fail(claim, RunError.TIMED_OUT)

        stored = self.store.get_run(self.user_id, run.id)

        self.assertEqual(stored.error, RunError.TIMED_OUT)
        self.assertEqual(
            [step.status for step in stored.steps], [StepStatus.COMPLETED] * 3
        )


class TextExtractionsTest(RunStoreTestCase):
    """Runs of another kind don't exist here, although they share the tables."""

    def setUp(self) -> None:
        """Read the file to the end."""
        super().setUp()
        self.extraction = self.completed_extraction(self.user_id, self.file_id)

    def test_not_found(self) -> None:
        """Every call that names a run."""
        extraction_id = self.extraction.id
        for call, values in (
            (self.store.get_run, ()),
            (self.store.has_finished, ()),
            (self.store.request_cancel, ()),
            (self.store.list_events, (0, 10)),
            (self.store.get_result, ()),
            (self.store.get_editable, ()),
            (self.store.request_render, (None, 3, _QUOTA)),
        ):
            with self.subTest(call=call.__name__):
                self.assert_refused(
                    ProblemCode.NOT_FOUND, call, self.user_id, extraction_id, *values
                )

    def test_not_listed(self) -> None:
        """Neither with all runs, nor with those of the file, nor as its pages."""
        self.new_extraction(self.user_id, self.file_id)
        files = [self.file_id]

        for file_id in (None, self.file_id):
            self.assertEqual(self.store.list_runs(self.user_id, file_id, 9, None), [])
        self.assertEqual(self.store.latest_runs(self.user_id, files), {})
        self.assertEqual(self.store.translated_pages(self.user_id, files), {})

        run, _ = self.create()
        self.new_extraction(self.user_id, self.file_id)
        self.assertEqual(
            self.store.latest_runs(self.user_id, files), {self.file_id: run}
        )
        self.assertEqual(self.store.list_runs(self.user_id, None, 1, None), [run])

    def test_counts_toward_the_limit(self) -> None:
        """Both kinds share the unfinished runs of an account."""
        self.new_extraction(self.user_id, self.file_id)

        self.assert_refused(
            ProblemCode.TOO_MANY_ACTIVE_RUNS, self.create, _OPTIONS, 1
        )


class LatestRunsTest(RunStoreTestCase):
    """The newest run of each file."""

    def test_newest_of_each_file(self) -> None:
        """Whatever its state, and nothing for a file without runs or not asked for."""
        self.create()
        newest, _ = self.create(RunOptions("eng", "fra"))
        newest = self.store.request_cancel(self.user_id, newest.id)
        other = self.new_run(self.user_id, b"%PDF-other")
        self.new_run(self.user_id, b"%PDF-not-asked-for")
        unused = self.new_file(self.user_id, b"%PDF-unused")

        latest = self.store.latest_runs(
            self.user_id, [self.file_id, unused.id, other.file_id, uuid7()]
        )

        self.assertEqual(latest, {self.file_id: newest, other.file_id: other})

    def test_files_of_others(self) -> None:
        """Left out, also next to one's own."""
        mine, _ = self.create()
        theirs = self.new_run(self.new_user().id, b"%PDF-theirs")

        self.assertEqual(
            self.store.latest_runs(self.user_id, [self.file_id, theirs.file_id]),
            {self.file_id: mine},
        )
        self.assertEqual(self.store.latest_runs(self.user_id, [theirs.file_id]), {})

    def test_no_files(self) -> None:
        """An empty page needs no runs."""
        self.create()

        self.assertEqual(self.store.latest_runs(self.user_id, []), {})


class TranslatedPagesTest(RunStoreTestCase):
    """How much of each file its completed runs translated."""

    def _complete(self, pages: tuple[int, ...] | None) -> None:
        """Translate some pages of the file, or all."""
        run, _ = self.create(RunOptions("eng", "es-MX", pages=pages, no_cache=True))
        key = self.cache_pdf(b"%PDF-" + run.id.bytes)
        self.executions.complete(self.claim(run), key, None, cache_hit=False)

    def _count(self) -> dict[UUID, int]:
        return self.store.translated_pages(self.user_id, [self.file_id])

    def test_only_completed_runs(self) -> None:
        """A queued or failed run adds nothing, and takes nothing away."""
        failed, _ = self.create()
        self.assertEqual(self._count(), {})
        self.executions.fail(self.claim(failed), RunError.TIMED_OUT)
        self.assertEqual(self._count(), {})

        self._complete((2,))
        self.create()

        self.assertEqual(self._count(), {self.file_id: 1})

    def test_each_page_once(self) -> None:
        """Runs of the same page, of another one and of all pages."""
        self._complete((2,))
        self._complete((2,))
        self.assertEqual(self._count(), {self.file_id: 1})
        self._complete((1,))
        self.assertEqual(self._count(), {self.file_id: 2})
        self._complete(None)
        self.assertEqual(self._count(), {self.file_id: 2})

    def test_while_rendering_again(self) -> None:
        """The run keeps its result."""
        run, _ = self.completed_run(self.user_id, b"%PDF-rendered")
        self.store.request_render(self.user_id, run.id, None, 3, _QUOTA)

        self.assertEqual(
            self.store.translated_pages(self.user_id, [run.file_id]), {run.file_id: 2}
        )

    def test_files_of_others(self) -> None:
        """Left out."""
        theirs, _ = self.completed_run(self.new_user().id, b"%PDF-theirs")

        self.assertEqual(
            self.store.translated_pages(self.user_id, [theirs.file_id]), {}
        )


class CancelTest(RunStoreTestCase):
    """Queued, running and finished runs."""

    def test_queued(self) -> None:
        """Over at once."""
        run, _ = self.create()

        canceled = self.store.request_cancel(self.user_id, run.id)

        self.assertEqual(canceled.status, RunStatus.CANCELED)
        self.assertIsNotNone(canceled.finished_at)

    def test_running_and_finished(self) -> None:
        """A running one is asked to stop; a finished one can't be."""
        run, _ = self.create()
        claim = self.claim(run)

        asked = self.store.request_cancel(self.user_id, run.id)
        self.assertEqual((asked.status, asked.finished_at), (RunStatus.RUNNING, None))
        self.executions.cancel(claim)

        self.assert_refused(
            ProblemCode.RUN_FINISHED, self.store.request_cancel, self.user_id, run.id
        )


class ResultTest(RunStoreTestCase):
    """Where the PDF of a run is."""

    def test_not_ready(self) -> None:
        """Before the run completes."""
        run, _ = self.create()

        self.assert_refused(
            ProblemCode.RESULT_NOT_READY, self.store.get_result, self.user_id, run.id
        )

    def test_completed(self) -> None:
        """With the key, or without once the SDK deleted the PDF."""
        run, _ = self.create()
        claim = self.claim(run)
        key = self.cache_pdf(b"%PDF-result")
        self.executions.complete(claim, key, None, cache_hit=False)

        self.assertEqual(
            self.store.get_result(self.user_id, run.id),
            FinishedResult("a.pdf", "es-MX", key, None),
        )
        with self.admin() as cursor:
            cursor.execute("DELETE FROM public.text2pdf_cache")
        self.assertIsNone(self.store.get_result(self.user_id, run.id).cache_key)

    def test_edited(self) -> None:
        """The PDF rendered with edits comes too, and its use is noted once a day."""
        run, _ = self.completed_run(self.user_id, b"%PDF-edited")
        with self.admin() as cursor:
            cursor.execute(
                "INSERT INTO api.edited_results (run_id, content, used_at)"
                " VALUES (%s, %s, CURRENT_TIMESTAMP - interval '2 days')",
                (run.id, b"%PDF-mine"),
            )

        self.assertEqual(self.store.get_result(self.user_id, run.id).edited, b"%PDF-mine")
        self.assertEqual(
            self.value(
                "SELECT used_at > CURRENT_TIMESTAMP - interval '1 minute'"
                " FROM api.edited_results"
            ),
            True,
        )
        with self.admin() as cursor:
            cursor.execute(
                "UPDATE api.edited_results"
                " SET used_at = CURRENT_TIMESTAMP - interval '1 hour'"
            )
        self.store.get_result(self.user_id, run.id)
        self.assertEqual(
            self.value(
                "SELECT used_at < CURRENT_TIMESTAMP - interval '1 minute'"
                " FROM api.edited_results"
            ),
            True,
        )

    def test_while_rendering(self) -> None:
        """The previous PDF stays available."""
        run, key = self.completed_run(self.user_id, b"%PDF-again")
        self.store.request_render(self.user_id, run.id, None, 3, _QUOTA)

        self.assertEqual(self.store.get_result(self.user_id, run.id).cache_key, key)

    def test_someone_else(self) -> None:
        """Not found."""
        run, _ = self.completed_run(self.user_id, b"%PDF-theirs")

        self.assert_refused(
            ProblemCode.NOT_FOUND, self.store.get_result, self.new_user().id, run.id
        )


class EditableTest(RunStoreTestCase):
    """What editing a run's text needs."""

    def test_completed(self) -> None:
        """The result's key, the chosen pages and the file's pages."""
        run, key = self.completed_run(self.user_id, b"%PDF-editable")

        self.assertEqual(
            self.store.get_editable(self.user_id, run.id), EditableRun(key, None, 2)
        )
        with self.admin() as cursor:
            cursor.execute(
                "UPDATE api.runs SET options = options || '{\"pages\": [2]}'"
            )
        self.assertEqual(self.store.get_editable(self.user_id, run.id).pages, (2,))

    def test_refused(self) -> None:
        """Someone else's, unfinished, and gone from the cache."""
        queued, _ = self.create()
        run, _ = self.completed_run(self.user_id, b"%PDF-gone")

        self.assert_refused(
            ProblemCode.NOT_FOUND, self.store.get_editable, self.new_user().id, run.id
        )
        self.assert_refused(
            ProblemCode.RESULT_NOT_READY, self.store.get_editable, self.user_id, queued.id
        )
        with self.admin() as cursor:
            cursor.execute("DELETE FROM public.text2pdf_cache")
        self.assert_refused(
            ProblemCode.RESULT_UNAVAILABLE, self.store.get_editable, self.user_id, run.id
        )


class RenderRequestTest(RunStoreTestCase):
    """Rendering the pages of a completed run again."""

    def setUp(self) -> None:
        """A completed run."""
        super().setUp()
        self.run, self.key = self.completed_run(self.user_id, b"%PDF-render")

    def _render(
        self, pages: tuple[int, ...] | None = (1,), max_active: int = 3
    ) -> Run:
        return self.store.request_render(
            self.user_id, self.run.id, pages, max_active, _QUOTA
        )

    def test_queued_again(self) -> None:
        """With the pages, the flag and a job, but the steps and result stay."""
        run = self._render((1, 2))

        self.assertEqual((run.status, run.rendering), (RunStatus.QUEUED, True))
        self.assertIsNone(run.finished_at)
        self.assertEqual(run.cache_hit, False)
        self.assertEqual(
            self.value("SELECT render_pages FROM api.runs WHERE id = %s", run.id),
            [1, 2],
        )
        events = self.store.list_events(self.user_id, run.id, 0, 10)
        self.assertEqual(events[-1].details.type, RunEventType.RUN_QUEUED)
        self.assertIsNone(self._render_all().finished_at)

    def _render_all(self) -> Run:
        with self.admin() as cursor:
            cursor.execute(
                "UPDATE api.runs SET status = 'completed', rendering = FALSE,"
                " render_pages = NULL, finished_at = CURRENT_TIMESTAMP"
            )
        run = self._render(None)
        self.assertIsNone(
            self.value("SELECT render_pages FROM api.runs WHERE id = %s", run.id)
        )
        return run

    def test_refused(self) -> None:
        """Someone else's, unfinished, active, failed or gone."""
        self.assert_refused(
            ProblemCode.NOT_FOUND,
            self.store.request_render,
            self.new_user().id,
            self.run.id,
            None,
            3,
            _QUOTA,
        )
        self._render()
        self.assert_refused(ProblemCode.RUN_ACTIVE, self._render)
        queued, _ = self.create()
        self.store.request_cancel(self.user_id, queued.id)
        self.assert_refused(
            ProblemCode.RESULT_NOT_READY,
            self.store.request_render,
            self.user_id,
            queued.id,
            None,
            3,
            _QUOTA,
        )

    def test_gone(self) -> None:
        """Without a PDF, there is nothing to render on."""
        with self.admin() as cursor:
            cursor.execute("DELETE FROM public.text2pdf_cache")

        self.assert_refused(ProblemCode.RESULT_UNAVAILABLE, self._render)

    def test_limits(self) -> None:
        """Unfinished runs and storage."""
        self.create()

        self.assert_refused(ProblemCode.TOO_MANY_ACTIVE_RUNS, self._render, (1,), 1)
        self.assert_refused(
            ProblemCode.STORAGE_FULL,
            self.store.request_render,
            self.user_id,
            self.run.id,
            None,
            3,
            StorageQuota(len(b"%PDF-content")),
        )

    def test_not_reused_by_a_new_run(self) -> None:
        """A run that renders is not the same work as a new run of the file."""
        self._render()

        self.assertTrue(self.create()[1])

    def test_canceled_while_queued(self) -> None:
        """The run is completed again, and keeps its result."""
        self._render()

        run = self.store.request_cancel(self.user_id, self.run.id)

        self.assertEqual((run.status, run.rendering), (RunStatus.COMPLETED, False))
        self.assertIsNotNone(run.finished_at)
        events = self.store.list_events(self.user_id, run.id, 0, 20)
        self.assertEqual(
            [event.details.type for event in events[-2:]],
            [RunEventType.RUN_QUEUED, RunEventType.RUN_COMPLETED],
        )


class RunStorePortTest(ModelTestCase):
    """The adapter follows its port."""

    def test_port(self) -> None:
        """Same methods and parameters."""
        self.assert_implements(PostgresRunStore, RunStore)
        self.assert_implements(PostgresRunStore, EventSource)

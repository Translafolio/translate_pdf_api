"""Totals that become increments."""

import unittest

from translate_pdf_api.domain.llm import LlmStep
from translate_pdf_api.domain.run import EventDetails, RunEventType, RunStepName
from translate_pdf_api.domain.token_meter import TokenMeter
from translate_pdf_api.domain.token_usage import StepTokens, TokenCounts


def _event(step: RunStepName, *tokens: StepTokens) -> EventDetails:
    return EventDetails(RunEventType.PAGE_COMPLETED, step, 1, tokens_so_far=tokens)


class TokenMeterTest(unittest.TestCase):
    """The events of one process."""

    def setUp(self) -> None:
        """Start at zero."""
        self.meter = TokenMeter()

    def test_pages_of_a_step(self) -> None:
        """Each page only adds what is new, and an unchanged total nothing."""
        added: list[tuple[StepTokens, ...]] = []
        for counts in (
            TokenCounts(10, 5, 1, 0),
            TokenCounts(25, 6, 2, 1),
            TokenCounts(25, 6, 2, 1),
        ):
            tokens = StepTokens(LlmStep.OCR, counts)
            added.append(self.meter.advance(_event(RunStepName.OCR, tokens)))

        self.assertEqual(
            added,
            [
                (StepTokens(LlmStep.OCR, TokenCounts(10, 5, 1, 0)),),
                (StepTokens(LlmStep.OCR, TokenCounts(15, 1, 1, 1)),),
                (),
            ],
        )

    def test_steps_and_purposes_apart(self) -> None:
        """Steps can overlap, and one of them can use several models."""
        layout = StepTokens(LlmStep.LAYOUT, TokenCounts(3, 3, 3, 0))
        fonts = StepTokens(LlmStep.FONT_SELECTION, TokenCounts(2, 2, 2, 0))
        translation = StepTokens(LlmStep.TRANSLATION, TokenCounts(9, 9, 9, 0))
        rendering, other = RunStepName.RENDERING, RunStepName.TRANSLATION

        self.assertEqual(self.meter.advance(_event(rendering, layout)), (layout,))
        self.assertEqual(self.meter.advance(_event(other, translation)), (translation,))
        self.assertEqual(self.meter.advance(_event(rendering, layout, fonts)), (fonts,))
        # The same model in another step counts from zero again.
        self.assertEqual(self.meter.advance(_event(other, layout)), (layout,))

    def test_events_without_tokens(self) -> None:
        """Add nothing."""
        self.assertEqual(self.meter.advance(EventDetails(RunEventType.CACHE_HIT)), ())

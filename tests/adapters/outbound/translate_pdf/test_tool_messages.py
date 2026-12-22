"""What the server and a tool's process tell each other."""

from typing import Literal

from translate_pdf_api.adapters.outbound.translate_pdf import tool_messages

from ....support.models import ModelTestCase


class ToolMessagesTest(ModelTestCase):
    """Both sides must agree on every key."""

    def test_tools(self) -> None:
        """Each tool has a name and its options."""
        self.assert_fields(tool_messages.MergeJson, {"name": Literal["merge"]})
        self.assert_fields(
            tool_messages.SplitJson,
            {"name": Literal["split"], "ranges": list[tuple[int, int]]},
        )
        self.assert_fields(
            tool_messages.CompressJson, {"name": Literal["compress"], "level": str}
        )
        self.assert_fields(
            tool_messages.RotateJson,
            {
                "name": Literal["rotate"],
                "quarter_turns": int,
                "pages": list[int] | None,
            },
        )
        self.assert_fields(
            tool_messages.ArrangeJson, {"name": Literal["arrange"], "pages": list[int]}
        )
        self.assert_fields(
            tool_messages.ImagesJson,
            {
                "name": Literal["images"],
                "page_size": str,
                "landscape": bool,
                "margin": str,
                "quarter_turns": list[int],
            },
        )

    def test_job_and_outcome(self) -> None:
        """Paths and an open file go in, and at most a problem comes out."""
        self.assert_fields(
            tool_messages.ToolJobJson,
            {"tool": tool_messages.ToolJson, "sources": list[str], "result": int},
        )
        self.assert_fields(tool_messages.ToolProblemJson, {"code": str, "title": str})
        self.assert_fields(
            tool_messages.ToolOutcomeJson,
            {"problem": tool_messages.ToolProblemJson | None},
        )

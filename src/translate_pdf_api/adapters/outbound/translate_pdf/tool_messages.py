"""What the server and the process that runs a tool tell each other, as JSON."""

from typing import Literal, TypedDict


class SplitJson(TypedDict):
    """Cut a PDF into one for each range, given by its two ends."""

    name: Literal["split"]
    ranges: list[tuple[int, int]]


class MergeJson(TypedDict):
    """Join PDFs."""

    name: Literal["merge"]


class CompressJson(TypedDict):
    """Make a PDF smaller."""

    name: Literal["compress"]
    level: str


class RotateJson(TypedDict):
    """Turn pages, or all of them."""

    name: Literal["rotate"]
    quarter_turns: int
    pages: list[int] | None


class ArrangeJson(TypedDict):
    """Choose and order pages."""

    name: Literal["arrange"]
    pages: list[int]


class ImagesJson(TypedDict):
    """Make a page of each picture. The turns are those of the sources, in order."""

    name: Literal["images"]
    page_size: str
    landscape: bool
    margin: str
    quarter_turns: list[int]


type ToolJson = (
    MergeJson | SplitJson | CompressJson | RotateJson | ArrangeJson | ImagesJson
)


class ToolJobJson(TypedDict):
    """What a tool process reads.

    ``result`` is the descriptor of an open file, which gets the new file. The server
    never opens a path that the process could have changed.
    """

    tool: ToolJson
    sources: list[str]
    result: int


class ToolProblemJson(TypedDict):
    """Why there is no new file. The code is one of the contract."""

    code: str
    title: str


class ToolOutcomeJson(TypedDict):
    """What a tool process answers."""

    problem: ToolProblemJson | None

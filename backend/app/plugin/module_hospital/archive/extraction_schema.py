from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, model_validator

MAX_PAGES = 200
MAX_FRAGMENTS = 600
MAX_FRAGMENT_CHARS = 4000
MAX_TOTAL_CHARS = 750_000
MAX_TABLES = 20
MAX_ROWS = 200
MAX_COLS = 50
MAX_CELL_CHARS = 4000
MAX_RENDER_EDGE = 1800
LOW_CONFIDENCE = 0.80
PDF = "application/pdf"
IMAGE_TYPES = {"image/jpeg": "JPEG", "image/png": "PNG", "image/webp": "WEBP"}
OFFICE_TYPES = {
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": ".docx",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": ".xlsx",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation": ".pptx",
}
SUPPORTED_TYPES = {PDF, *IMAGE_TYPES, *OFFICE_TYPES, "text/plain"}


FragmentText = Annotated[str, Field(max_length=MAX_FRAGMENT_CHARS)]
CellText = Annotated[str, Field(max_length=MAX_CELL_CHARS)]
ReviewRow = Annotated[list[CellText], Field(min_length=1, max_length=MAX_COLS)]
ReviewTable = Annotated[list[ReviewRow], Field(min_length=1, max_length=MAX_ROWS)]
MAX_REVIEW_BODY = 6 * 1024 * 1024


class ExtractionInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_pages: int | None = Field(default=None, ge=1, le=MAX_PAGES)
    retry_attempt: int | None = Field(default=None, ge=1)


class ProofreadInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    revision: int = Field(ge=0)
    fragments: list[FragmentText] = Field(max_length=MAX_FRAGMENTS)
    tables: list[ReviewTable] = Field(max_length=MAX_TABLES)
    supplement: str = Field(default="", max_length=MAX_FRAGMENT_CHARS)
    note: str = Field(default="", max_length=500)

    @model_validator(mode="after")
    def bounded_review(self):
        size = sum(map(len, self.fragments)) + sum(len(cell) for table in self.tables for row in table for cell in row)
        if size + len(self.supplement) > MAX_TOTAL_CHARS:
            raise ValueError("校对内容过长")
        if any(any(len(row) != len(table[0]) for row in table) for table in self.tables):
            raise ValueError("同一表格的各行须有相同的列数")
        return self

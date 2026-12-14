from pydantic import Field, PositiveInt

from .schema import BusinessType, Input


class KnowledgeFilters(Input):
    q: str = Field(default="", max_length=120)
    business_type: BusinessType | None = None
    project_id: PositiveInt | None = None


class KnowledgeSearchInput(KnowledgeFilters):
    offset: int = Field(default=0, ge=0)


class KnowledgeSearchSave(Input):
    name: str = Field(min_length=1, max_length=60)
    filters: KnowledgeFilters

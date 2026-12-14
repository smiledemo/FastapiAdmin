from pathlib import PurePosixPath
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, PositiveInt, StringConstraints, model_validator

from ..extraction_schema import SUPPORTED_TYPES
from ..schema import ArchiveVersionInput, UploadInput

Action = Literal["view", "search", "preview", "download", "print"]
PROBED_ACTIONS = ("view", "search", "preview", "download", "print")
Key = Annotated[str, StringConstraints(min_length=1, max_length=64, pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_.-]*$")]
SourceKey = Annotated[str, StringConstraints(min_length=1, max_length=100, pattern=r"^[^\x00-\x1f\x7f]+$")]


class StrictInput(BaseModel):
    model_config = ConfigDict(extra="forbid")


class AccessProbe(StrictInput):
    user_id: PositiveInt
    allow: list[Action] = Field(max_length=len(PROBED_ACTIONS))

    @model_validator(mode="after")
    def distinct_actions(self):
        if set(self.allow) and "view" not in self.allow:
            raise ValueError("允许检索或调阅须同时允许档案查看")
        if len(set(self.allow)) != len(self.allow):
            raise ValueError("同一账号的操作不得重复")
        self.allow.sort()
        return self


class SourceVersion(StrictInput):
    revision: SourceKey
    path: str = Field(min_length=1, max_length=500)
    original: UploadInput
    metadata: ArchiveVersionInput
    expect_text: bool = True
    access: list[AccessProbe] = Field(min_length=2, max_length=20)

    @model_validator(mode="after")
    def verify_expectations(self):
        rel = PurePosixPath(self.path)
        if rel.is_absolute() or not rel.parts or ".." in rel.parts or "\\" in self.path or "\x00" in self.path:
            raise ValueError("原件路径须在源目录下且为相对路径")
        if self.expect_text and self.original.media_type not in SUPPORTED_TYPES:
            raise ValueError("此文件格式不支持正文索引，请明确是否仅核对元数据")
        if len({probe.user_id for probe in self.access}) != len(self.access):
            raise ValueError("权限验证账号不得重复")
        if not any(probe.allow for probe in self.access) or all(probe.allow for probe in self.access):
            raise ValueError("权限样本须同时包含获准查看及禁止访问的账号")
        self.access.sort(key=lambda probe: probe.user_id)
        return self


class SourceDocument(StrictInput):
    key: SourceKey
    sample: bool = False
    versions: list[SourceVersion] = Field(min_length=1, max_length=50)

    @model_validator(mode="after")
    def unique_versions(self):
        if len({version.revision for version in self.versions}) != len(self.versions):
            raise ValueError("同一档案的历史版本标识不得重复")
        return self


class MigrationManifest(StrictInput):
    source: Key
    batch: Key
    documents: list[SourceDocument] = Field(min_length=1, max_length=500)

    @model_validator(mode="after")
    def check_inventory(self):
        if len({document.key for document in self.documents}) != len(self.documents):
            raise ValueError("源档案标识不得重复")
        sample_count = sum(len(document.versions) for document in self.documents if document.sample)
        if not 1 <= sample_count <= 25:
            raise ValueError("须指定含 1 至 25 个版本的抽样档案，样本须包含其完整版本链")
        if sum(len(document.versions) for document in self.documents) > 1000:
            raise ValueError("单批清单最多 1000 个档案版本")
        self.documents.sort(key=lambda document: document.key)
        return self

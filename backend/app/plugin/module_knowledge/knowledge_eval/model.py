

from datetime import datetime
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy import (
    Index, UniqueConstraint, String, Integer, Text, Boolean, JSON, DateTime,
    ForeignKey, Float,
)

from app.core.base_model import ModelMixin, TenantMixin, UserMixin
from app.utils.datetime_utils import utc_now


class EvaluationDataset(ModelMixin, UserMixin, TenantMixin):
    """评估数据集模型"""

    __tablename__: str = "evaluation_datasets"
    __table_args__ = (
        UniqueConstraint("dataset_id", name="uq_evaluation_datasets_dataset_id"),
        Index("ix_evaluation_datasets_kb_id", "kb_id"),
        {"comment": "评估数据集表"},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True, comment="主键 ID")
    dataset_id: Mapped[str] = mapped_column(String(64), nullable=False, comment="数据集唯一 ID 编码")
    kb_id: Mapped[str] = mapped_column(
        String(80), nullable=False, comment="所属知识库 ID"
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False, comment="数据集名称")
    description: Mapped[str | None] = mapped_column(Text, nullable=True, comment="数据集描述")
    item_count: Mapped[int | None] = mapped_column(Integer, nullable=False, default=0, comment="题目数量")
    has_gold_chunks: Mapped[bool | None] = mapped_column(
        Boolean, nullable=False, default=False, comment="是否包含标准分块"
    )
    has_gold_answers: Mapped[bool | None] = mapped_column(
        Boolean, nullable=False, default=False, comment="是否包含标准答案"
    )
    build_metadata: Mapped[dict | None] = mapped_column(JSON, nullable=True, comment="构建元数据")
    created_by: Mapped[str | None] = mapped_column(String(64), nullable=True, comment="创建者 ID")
    created_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), default=utc_now, comment="创建时间"
    )
    updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now, comment="更新时间"
    )


class EvaluationDatasetItem(ModelMixin, UserMixin, TenantMixin):
    """评估数据集题目模型"""

    __tablename__: str = "evaluation_dataset_items"
    __table_args__ = (
        UniqueConstraint("item_id", name="uq_evaluation_dataset_items_item_id"),
        UniqueConstraint("dataset_id", "item_index", name="uq_evaluation_dataset_items_dataset_index"),
        Index("ix_evaluation_dataset_items_dataset_index", "dataset_id", "item_index"),
        Index("ix_evaluation_dataset_items_dataset_id", "dataset_id"),
        Index("ix_evaluation_dataset_items_kb_id", "kb_id"),
        {"comment": "评估数据集题目表"},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True, comment="主键 ID")
    item_id: Mapped[str] = mapped_column(String(64), nullable=False, comment="题目唯一 ID 编码")
    dataset_id: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        comment="所属数据集 ID",
    )
    kb_id: Mapped[str] = mapped_column(
        String(80), nullable=False, comment="所属知识库 ID"
    )
    item_index: Mapped[int] = mapped_column(Integer, nullable=False, comment="题目序号")
    query_text: Mapped[str] = mapped_column(Text, nullable=False, comment="查询文本")
    gold_chunk_ids: Mapped[list | None] = mapped_column(JSON, nullable=True, comment="标准答案分块 ID 列表")
    gold_answer: Mapped[str | None] = mapped_column(Text, nullable=True, comment="标准答案")
    created_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), default=utc_now, comment="创建时间"
    )


class EvaluationRun(ModelMixin, UserMixin, TenantMixin):
    """评估运行模型"""

    __tablename__: str = "evaluation_runs"
    __table_args__ = (
        UniqueConstraint("run_id", name="uq_evaluation_runs_run_id"),
        Index("ix_evaluation_runs_kb_id", "kb_id"),
        Index("ix_evaluation_runs_dataset_id", "dataset_id"),
        Index("ix_evaluation_runs_status", "status"),
        Index("ix_evaluation_runs_started_at", "started_at"),
        {"comment": "评估运行表"},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True, comment="主键 ID")
    run_id: Mapped[str] = mapped_column(String(64), nullable=False, comment="运行唯一 ID 编码")
    name: Mapped[str] = mapped_column(String(255), nullable=False, comment="运行名称")
    kb_id: Mapped[str] = mapped_column(
        String(80), nullable=False, comment="所属知识库 ID"
    )
    dataset_id: Mapped[str | None] = mapped_column(
        String(64),
        nullable=True,
        comment="关联数据集 ID",
    )
    status: Mapped[str | None] = mapped_column(
        String(32), nullable=False, default="running", comment="运行状态"
    )
    retrieval_config: Mapped[dict | None] = mapped_column(JSON, nullable=True, comment="检索配置")
    metrics: Mapped[dict | None] = mapped_column(JSON, nullable=True, comment="评估指标")
    overall_score: Mapped[float | None] = mapped_column(Float, nullable=True, comment="总体得分")
    total_items: Mapped[int | None] = mapped_column(Integer, nullable=False, default=0, comment="总题目数")
    completed_items: Mapped[int | None] = mapped_column(Integer, nullable=False, default=0, comment="已完成题目数")
    started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), default=utc_now, comment="开始时间"
    )
    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, comment="完成时间"
    )
    created_by: Mapped[str | None] = mapped_column(String(64), nullable=True, comment="创建者 ID")


class EvaluationRunItem(ModelMixin, UserMixin, TenantMixin):
    """评估逐题结果模型"""

    __tablename__: str = "evaluation_run_items"
    __table_args__ = (
        UniqueConstraint("run_id", "item_index", name="uq_evaluation_run_items_run_index"),
        Index("ix_evaluation_run_items_run_index", "run_id", "item_index"),
        Index("ix_evaluation_run_items_run_id", "run_id"),
        Index("ix_evaluation_run_items_dataset_item_id", "dataset_item_id"),
        {"comment": "评估逐题结果表"},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True, comment="主键 ID")
    run_id: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        comment="所属运行 ID",
    )
    dataset_item_id: Mapped[str | None] = mapped_column(
        String(64),
        nullable=True,
        comment="关联数据集题目 ID",
    )
    item_index: Mapped[int] = mapped_column(Integer, nullable=False, comment="题目序号")
    query_text: Mapped[str] = mapped_column(Text, nullable=False, comment="查询文本")
    gold_chunk_ids: Mapped[list | None] = mapped_column(JSON, nullable=True, comment="标准答案分块 ID 列表")
    gold_answer: Mapped[str | None] = mapped_column(Text, nullable=True, comment="标准答案")
    generated_answer: Mapped[str | None] = mapped_column(Text, nullable=True, comment="生成的答案")
    retrieved_chunks: Mapped[list | None] = mapped_column(JSON, nullable=True, comment="检索到的分块")
    metrics: Mapped[dict | None] = mapped_column(JSON, nullable=True, comment="评估指标")
    created_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), default=utc_now, comment="创建时间"
    )
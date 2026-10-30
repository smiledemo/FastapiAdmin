"""用户级 Memory 开关。"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field
from sqlalchemy import Boolean, DateTime, Integer, String, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from app.core.base_model import MappedBase
from app.utils.datetime_utils import format_utc_datetime, utc_now_naive


class UserConfigRecord(MappedBase):
    __tablename__ = "user_config"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    uid: Mapped[str] = mapped_column(String(64), nullable=False, unique=True, index=True)
    enable_memory: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utc_now_naive)
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utc_now_naive, onupdate=utc_now_naive)


class UserConfigSchema(BaseModel):
    enable_memory: bool = Field(default=False)


class UserConfig:
    def __init__(self, uid: str, schema: UserConfigSchema | None = None, updated_at: datetime | None = None):
        self.uid = uid
        self.schema = schema or UserConfigSchema()
        self.updated_at = updated_at

    @classmethod
    async def load(cls, db: AsyncSession, uid: str, *, for_update: bool = False) -> UserConfig:
        stmt = select(UserConfigRecord).where(UserConfigRecord.uid == uid)
        if for_update:
            stmt = stmt.with_for_update()
        record = await db.scalar(stmt)
        return cls(uid, UserConfigSchema(enable_memory=bool(record.enable_memory)), record.updated_at) if record else cls(uid)

    async def save(self, db: AsyncSession) -> UserConfig:
        now = utc_now_naive()
        values = {"enable_memory": self.schema.enable_memory, "updated_at": now}
        result = await db.execute(update(UserConfigRecord).where(UserConfigRecord.uid == self.uid).values(**values))
        if result.rowcount == 0:
            db.add(UserConfigRecord(uid=self.uid, enable_memory=self.schema.enable_memory, created_at=now, updated_at=now))
        try:
            await db.commit()
        except IntegrityError:
            await db.rollback()
            result = await db.execute(update(UserConfigRecord).where(UserConfigRecord.uid == self.uid).values(**values))
            if result.rowcount == 0:
                raise
            await db.commit()
        return type(self)(self.uid, self.schema, now)

    def dump_config(self) -> dict[str, str | bool | None]:
        return {
            "uid": self.uid,
            "enable_memory": self.schema.enable_memory,
            "updated_at": format_utc_datetime(self.updated_at),
        }

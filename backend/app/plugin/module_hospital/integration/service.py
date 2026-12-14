"""Tenant-scoped discovery metadata for the phase 6A handoff."""

from fastapi import HTTPException
from sqlalchemy import func, select

from app.api.v1.module_platform.tenant.model import TenantModel
from app.api.v1.module_system.dept.model import DeptModel

from ..access import INVENTORY_EDIT, INVENTORY_REVIEW, utcnow
from ..model import Organisation
from ..service import FoundationService, public
from .model import IntegrationInventory
from .schema import SYSTEMS, InterfaceDetails, InventoryInput, StandardDetails

SOURCE_REQUIRED = {
    "product": "系统产品", "vendor": "厂商或自研单位", "source_version": "系统版本", "protocol": "协议",
    "topology": "只读接入方式", "interface_reference": "接口文档编号", "grain": "记录粒度",
    "encoding": "编码及口径", "fields": "字段清单", "primary_key": "主键",
    "change_mode": "增量策略", "deletion": "删除语义", "frequency": "采集频率", "service_window": "服务窗口",
    "owner_id": "接口负责人", "department_id": "归口科室", "failure_policy": "失败处理",
    "protection": "数据保护等级", "sample_reference": "脱敏样例凭据",
}
STANDARD_REQUIRED = {"version": "版本", "source_reference": "来源文件或文号", "sha256": "来源文件 SHA-256", "scope": "适用范围"}
PROVINCIAL_REQUIRED = {"publisher": "发布机构", "published_on": "发布日期", "effective_from": "生效日期"}
RECORD_FIELDS = (
    "id", "kind", "code", "title", "group_code", "status", "revision", "exclusion",
    "submitted_by", "reviewed_by", "last_editor_id", "note", "created_at", "updated_at",
)
ASSESSMENT_SAMPLE = InventoryInput.model_validate({
    "entry": {
        "kind": "standard", "code": "SD-ASSESSMENT-2025-SAMPLE", "title": "山东省三级医院等级评审指标 2025 样例",
        "details": {
            "purpose": "assessment_reference", "version": "2025版",
            "source_reference": "山东省三级医院等级评审指标2025版.xlsx · 工作表「最新」",
            "sha256": "6373a069e44a7380a6eeee52cfaf4c6225b52c636c9118cee27215ec77f9e9d1",
            "scope": "用户提供的评审资料样例，供核对分子、分母和指标口径；正式来源和适用范围由院方确认。",
        },
    },
})


def missing_details(kind, details):
    if kind == "interface":
        expected = SOURCE_REQUIRED
        if details["change_mode"] == "watermark":
            expected = expected | {"watermark_field": "水位字段"}
    else:
        expected = STANDARD_REQUIRED
        if details["purpose"] == "provincial_dataset":
            expected = expected | PROVINCIAL_REQUIRED
    return [label for key, label in expected.items() if not details.get(key)]


class IntegrationInventoryService(FoundationService):
    async def capabilities(self):
        edit = await self.can_manage(INVENTORY_EDIT)
        review = await self.can_manage(INVENTORY_REVIEW)
        return {"edit": edit, "review": review, "visible": edit or review}

    async def require_view(self):
        access = await self.capabilities()
        if not access["visible"]:
            raise HTTPException(403, "缺少数据接入摸底台账权限")
        return access

    def records(self):
        return select(IntegrationInventory).where(IntegrationInventory.tenant_id == self.tenant_id)

    @staticmethod
    def describe(row):
        return dict(public(row, *RECORD_FIELDS), details=row.payload, missing=missing_details(row.kind, row.payload))

    async def options(self):
        access = await self.require_view()
        return dict(access, systems=SYSTEMS)

    async def owners(self, keyword, offset):
        await self.require(INVENTORY_EDIT)
        return await self.eligible_people(keyword, offset)

    async def departments(self):
        await self.require(INVENTORY_EDIT)
        rows = await self.db.scalars(select(DeptModel).join(Organisation, Organisation.dept_id == DeptModel.id).where(
            DeptModel.tenant_id == self.tenant_id, Organisation.tenant_id == self.tenant_id,
            DeptModel.status == 0, DeptModel.is_deleted.is_(False),
        ).order_by(DeptModel.name, DeptModel.id))
        return [public(row, "id", "name", "code") for row in rows]

    async def readiness(self):
        await self.require_view()
        rows = await self.db.execute(self.records().with_only_columns(
            IntegrationInventory.kind, IntegrationInventory.group_code, IntegrationInventory.status, func.count(),
        ).group_by(IntegrationInventory.kind, IntegrationInventory.group_code, IntegrationInventory.status))
        counts = {(kind, group, status): count for kind, group, status, count in rows}

        def bucket(kind, group):
            return {status: counts.get((kind, group, status), 0) for status in ("draft", "submitted", "confirmed", "excluded")}

        return {
            "sources": [dict(code=code, name=name, **bucket("interface", code)) for code, name in SYSTEMS.items()],
            "provincial_dataset": bucket("standard", "provincial_dataset"),
            "assessment_reference": bucket("standard", "assessment_reference"),
            "national_reference": bucket("standard", "national_reference"),
        }

    async def list_entries(self, kind, group, status, offset):
        await self.require_view()
        query = self.records().where(IntegrationInventory.kind == kind)
        if group:
            query = query.where(IntegrationInventory.group_code == group)
        if status:
            query = query.where(IntegrationInventory.status == status)
        rows = list(await self.db.scalars(query.order_by(IntegrationInventory.id.desc()).offset(offset).limit(51)))
        return {"items": [self.describe(row) for row in rows[:50]], "has_more": len(rows) > 50}

    async def record(self, record_id, *, lock=False):
        query = self.records().where(IntegrationInventory.id == record_id)
        if lock:
            query = query.with_for_update().execution_options(populate_existing=True)
        row = await self.db.scalar(query)
        if row is None:
            raise HTTPException(404, "本院没有该摸底记录")
        return row

    async def detail(self, record_id):
        await self.require_view()
        return self.describe(await self.record(record_id))

    async def check_source_contacts(self, data):
        if data.owner_id is not None:
            await self.user(data.owner_id)
        if data.department_id is not None:
            await self.department(data.department_id)

    async def save(self, data, record_id=None, *, sample=False):
        await self.require(INVENTORY_EDIT)
        if record_id is None:
            await self.db.execute(select(TenantModel.id).where(TenantModel.id == self.tenant_id).with_for_update())
            if data.revision is not None:
                raise HTTPException(422, "新登记无需填写修订号")
        entry = data.entry
        details = entry.details.model_dump(mode="json")
        group = entry.details.system if entry.kind == "interface" else entry.details.purpose
        if entry.kind == "standard" and entry.code == ASSESSMENT_SAMPLE.entry.code:
            baseline = ASSESSMENT_SAMPLE.entry.details.model_dump(mode="json")
            if any(details[key] != baseline[key] for key in ("purpose", "source_reference", "sha256")):
                raise HTTPException(422, "评审样例的资料类型和来源须保持登记依据")
        if group == "provincial_dataset" and details["sha256"] == ASSESSMENT_SAMPLE.entry.details.sha256:
            raise HTTPException(422, "评审指标样例的校验值不能用于省级报送规范")
        if entry.kind == "interface":
            await self.check_source_contacts(entry.details)
        if record_id is None:
            existing = await self.db.scalar(self.records().where(
                IntegrationInventory.kind == entry.kind, IntegrationInventory.code == entry.code,
            ))
            if existing is not None:
                if not sample and (existing.payload != details or existing.title != entry.title):
                    raise HTTPException(409, "登记编码已存在，请选择对应记录编辑")
                return self.describe(existing)
            now = utcnow()
            row = IntegrationInventory(
                tenant_id=self.tenant_id, kind=entry.kind, code=entry.code, title=entry.title,
                group_code=group, status="draft", revision=0, payload=details, exclusion=False,
                last_editor_id=self.user_id, created_at=now, updated_at=now,
            )
            self.db.add(row)
            await self.flush()
            self.audit("integration.inventory.create", row.id, kind=row.kind, code=row.code)
            return self.describe(row)
        row = await self.record(record_id, lock=True)
        if row.kind != entry.kind or row.code != entry.code:
            raise HTTPException(422, "登记类型和编码须沿用原记录")
        if data.revision != row.revision or row.status != "draft":
            raise HTTPException(409, "记录已更新，或当前状态禁止修改")
        row.title, row.group_code, row.payload = entry.title, group, details
        row.last_editor_id, row.updated_at = self.user_id, utcnow()
        row.revision += 1
        self.audit("integration.inventory.edit", row.id, kind=row.kind, code=row.code, revision=row.revision)
        return self.describe(row)

    async def register_sample(self):
        return await self.save(ASSESSMENT_SAMPLE, sample=True)

    async def check_complete(self, row):
        gaps = missing_details(row.kind, row.payload)
        if gaps:
            raise HTTPException(422, "待补信息：" + "、".join(gaps))
        if row.kind == "interface":
            await self.check_source_contacts(InterfaceDetails.model_validate(row.payload))
        else:
            StandardDetails.model_validate(row.payload)

    async def act(self, record_id, data):
        action = data.action
        editor_action = action in ("submit", "submit_exclusion", "withdraw")
        await self.require(INVENTORY_EDIT if editor_action else INVENTORY_REVIEW)
        row = await self.record(record_id, lock=True)
        if data.revision != row.revision:
            raise HTTPException(409, "记录已更新，请刷新后操作")
        transitions = {
            "submit": ("draft",), "submit_exclusion": ("draft",), "withdraw": ("submitted",),
            "approve": ("submitted",), "return": ("submitted",), "reopen": ("confirmed", "excluded"),
        }
        if row.status not in transitions[action]:
            raise HTTPException(409, "当前状态禁止此操作")
        if action == "withdraw" and self.user_id != row.submitted_by:
            raise HTTPException(403, "只有提交人可以撤回")
        if action in ("approve", "return") and self.user_id in (row.last_editor_id, row.submitted_by):
            raise HTTPException(403, "提交人及最后登记人须回避复核")
        if action == "submit" or (action == "approve" and not row.exclusion):
            await self.check_complete(row)
        previous = row.status
        if action in ("submit", "submit_exclusion"):
            row.status = "submitted"
            row.exclusion = action == "submit_exclusion"
            row.submitted_by = self.user_id
            row.reviewed_by = None
        elif action == "approve":
            row.status = "excluded" if row.exclusion else "confirmed"
            row.reviewed_by = self.user_id
        else:
            row.status = "draft"
            row.exclusion = False
            row.submitted_by = None
            row.reviewed_by = None
        row.note = data.reason
        row.revision += 1
        row.updated_at = utcnow()
        audit = {"kind": row.kind, "code": row.code, "from_status": previous, "status": row.status,
                 "revision": row.revision, "reason": row.note, "exclusion": row.exclusion}
        if action in ("submit", "submit_exclusion", "approve"):
            audit["snapshot"] = {"title": row.title, "group_code": row.group_code, "details": row.payload}
        self.audit(f"integration.inventory.{action}", row.id, **audit)
        return self.describe(row)

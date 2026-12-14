from hashlib import sha256
from json import dumps
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import and_, func, or_, select
from sqlalchemy.exc import IntegrityError

from app.api.v1.module_system.dept.model import DeptModel
from app.api.v1.module_system.user.model import UserModel

from ..access import MANAGE, HospitalAccessService, utcnow
from ..model import Campus, Grant, HospitalRole, Organisation, Resource, ResourceCampus
from ..report.model import HospitalReport
from ..service import FoundationService, public
from .migration.checks import migration_entry
from .model import Archive, ArchiveApproval, ArchiveCategory, ArchiveDirectory, ArchiveObject, ArchiveVersion
from .schema import AppendVersionInput, ArchiveVersionInput, CatalogInput, ConfirmedOriginal


def digest(value) -> str:
    return sha256(dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def latest_approval(tenant_id, version_id):
    return (
        select(ArchiveApproval)
        .where(ArchiveApproval.tenant_id == tenant_id, ArchiveApproval.version_id == version_id)
        .order_by(ArchiveApproval.submitted_revision.desc())
        .limit(1)
    )


def workflow_state(resource_state: str, approval_status: str | None) -> str:
    if resource_state == "draft":
        return {"pending": "pending_review", "approved": "approved"}.get(approval_status, "draft")
    return "archived" if resource_state == "frozen" else resource_state


class ArchiveService(FoundationService):
    async def user_can_access(self, user_id, resource_id, action):
        return await self.person_has_access(user_id, resource_id, action, "archive:view")

    async def person_has_access(self, user_id, resource_id, action, view, *, include_voided=False):
        access = HospitalAccessService(self.db, self.tenant_id, user_id)
        if include_voided:
            return bool(await self.db.scalar(select(Resource.id).where(
                Resource.id == resource_id, await access.scope_query(action, include_voided=True),
                await access.scope_query(view, include_voided=True),
            )))
        return await access.authorize(action, resource_id) and (action == view or await access.authorize(view, resource_id))

    async def authorized_people(self, resource_id, action, after, keyword, *, include_self=False, view="archive:view", include_voided=False):
        roles = await self.db.execute(select(HospitalRole.id, HospitalRole.actions).where(HospitalRole.tenant_id == self.tenant_id))
        role_ids = [role_id for role_id, actions in roles if action in actions]
        now = utcnow()
        query = (
            select(UserModel.id, UserModel.name, UserModel.username)
            .join(Grant, and_(Grant.user_id == UserModel.id, Grant.tenant_id == UserModel.tenant_id))
            .where(
                UserModel.tenant_id == self.tenant_id,
                UserModel.is_deleted.is_(False),
                UserModel.status == 0,
                UserModel.id > after,
                Grant.role_id.in_(role_ids),
                Grant.effect == "allow",
                Grant.revoked_at.is_(None),
                Grant.starts_at <= now,
                or_(Grant.ends_at.is_(None), Grant.ends_at > now),
            )
        )
        if not include_self:
            query = query.where(UserModel.id != self.user_id)
        if keyword:
            query = query.where(or_(UserModel.name.contains(keyword, autoescape=True), UserModel.username.contains(keyword, autoescape=True)))
        candidates = (await self.db.execute(query.distinct().order_by(UserModel.id).limit(101))).all()
        results = []
        for index, (user_id, name, username) in enumerate(candidates[:100]):
            if await self.person_has_access(user_id, resource_id, action, view, include_voided=include_voided):
                results.append({"id": user_id, "name": name, "username": username})
                if len(results) == 30:
                    return {"items": results, "after": user_id if index + 1 < len(candidates) else None}
        return {"items": results, "after": candidates[99][0] if len(candidates) == 101 else None}

    async def catalog(self, model, offset: int):
        if not await self.can_manage(MANAGE):
            grants = await self.grants("archive:view") + await self.grants("archive:edit")
            if not any(grant.effect == "allow" for grant in grants):
                raise HTTPException(403, "缺少档案目录访问授权")
        rows = await self.db.scalars(select(model).where(model.tenant_id == self.tenant_id).order_by(model.id).offset(offset).limit(50))
        fields = ("id", "code", "name", "parent_id") if model is ArchiveDirectory else ("id", "code", "name")
        return [public(row, *fields) for row in rows]

    async def create_catalog(self, model, data: CatalogInput):
        await self.require(MANAGE)
        values = data.model_dump()
        if values.get("parent_id") is not None:
            await self.scoped(ArchiveDirectory, values["parent_id"])
        row = model(tenant_id=self.tenant_id, **values)
        self.db.add(row)
        await self.flush()
        action = "archive.directory.create" if model is ArchiveDirectory else "archive.category.create"
        self.audit(action, row.id, code=row.code)
        return row.id

    def version_rows(self):
        approval = latest_approval(ArchiveVersion.tenant_id, ArchiveVersion.id).with_only_columns(ArchiveApproval.status).correlate(ArchiveVersion).scalar_subquery()
        return (
            select(ArchiveVersion, Resource, ArchiveObject, Archive.current_version_id, approval)
            .join(Resource, and_(Resource.id == ArchiveVersion.resource_id, Resource.tenant_id == ArchiveVersion.tenant_id))
            .join(Archive, and_(Archive.id == ArchiveVersion.archive_id, Archive.tenant_id == ArchiveVersion.tenant_id))
            .outerjoin(ArchiveObject, and_(ArchiveObject.version_id == ArchiveVersion.id, ArchiveObject.tenant_id == ArchiveVersion.tenant_id))
            .where(ArchiveVersion.tenant_id == self.tenant_id)
        )

    @staticmethod
    def version_metadata(version, resource, original, current_version_id, approval_status):
        original_metadata = public(original, "sha256", "byte_size", "media_type") if original else None
        if original and original.scan_pages:
            original_metadata["scan_page_count"] = original.scan_output_pages
            original_metadata["scan_acquisition"] = [
                {field: page.get(field) for field in ("position", "captured_at", "device_at", "server_received_at", "pdf_pages")
                 if field != "pdf_pages" or field in page} for page in original.scan_pages
            ]
        result = public(
            version,
            "id",
            "archive_id",
            "version_no",
            "base_version_id",
            "resource_id",
            "directory_id",
            "category_id",
            "document_number",
            "formed_on",
            "valid_from",
            "valid_until",
            "responsible_user_id",
            "retention_years",
            "retention_permanent",
            "paper_location",
            "created_by",
            "created_at",
            "organisation_snapshot",
        )
        result.update(
            title=resource.name,
            owner_dept_id=resource.owner_dept_id,
            campus_ids=[campus["id"] for campus in version.organisation_snapshot["campuses"]],
            classification=resource.classification,
            state=resource.state,
            workflow_state=workflow_state(resource.state, approval_status),
            is_current=version.id == current_version_id,
            original=original_metadata,
        )
        return result

    async def draft_state(self, version_id, resource_state):
        if resource_state != "draft":
            return resource_state
        approval_status = await self.db.scalar(latest_approval(self.tenant_id, version_id).with_only_columns(ArchiveApproval.status))
        return workflow_state(resource_state, approval_status)

    async def can_read_workflow_extraction(self, version_id, resource_id):
        approval = await self.db.scalar(latest_approval(self.tenant_id, version_id))
        if not approval:
            return False
        if approval.status == "pending":
            return approval.active_reviewer_id == self.user_id and approval.due_at > utcnow() and await self.authorize("archive:approve", resource_id)
        if approval.status == "approved":
            return (approval.active_reviewer_id == self.user_id and await self.authorize("archive:approve", resource_id)) or await self.authorize("archive:publish", resource_id)
        return False

    async def version(self, version_id: int):
        row = (await self.db.execute(self.version_rows().where(ArchiveVersion.id == version_id, await self.scope_query("archive:view")))).one_or_none()
        if row is None:
            raise HTTPException(404, "未找到可访问的档案版本")
        return self.version_metadata(*row)

    async def versions(self, archive_id: int, offset: int):
        rows = await self.db.execute(
            self.version_rows().where(ArchiveVersion.archive_id == archive_id, await self.scope_query("archive:view")).order_by(ArchiveVersion.version_no.desc()).offset(offset).limit(50)
        )
        return [self.version_metadata(*row) for row in rows]

    async def list_intake(self, offset: int):
        rows = await self.db.execute(
            self.version_rows().where(await self.scope_query("archive:view")).order_by(ArchiveVersion.id.desc()).offset(offset).limit(50)
        )
        return [self.version_metadata(*row) for row in rows]

    async def intake_options(self):
        edit_grants = [grant for grant in await self.grants("archive:edit") if grant.effect == "allow"]
        grants = [grant for grant in edit_grants if grant.scope in {"hospital", "department", "campus"}]
        manage = await self.can_manage(MANAGE)
        options = {
            "can_create": bool(grants),
            "can_manage_catalog": manage,
            "can_read_catalog": manage or bool(edit_grants) or any(grant.effect == "allow" for grant in await self.grants("archive:view")),
            "max_classification": max((grant.max_classification for grant in grants), default=0),
            "departments": [],
            "campuses": [],
        }
        if grants:
            department_query = (
                select(DeptModel)
                .join(Organisation, and_(Organisation.tenant_id == DeptModel.tenant_id, Organisation.dept_id == DeptModel.id))
                .where(DeptModel.tenant_id == self.tenant_id, DeptModel.is_deleted.is_(False), DeptModel.status == 0)
                .order_by(DeptModel.name, DeptModel.id)
            )
            if all(grant.scope == "department" for grant in grants):
                department_query = department_query.where(DeptModel.id.in_([grant.scope_id for grant in grants]))
            departments = await self.db.scalars(department_query)
            campuses = await self.db.scalars(select(Campus).where(Campus.tenant_id == self.tenant_id, Campus.active.is_(True)).order_by(Campus.name, Campus.id))
            options["departments"] = [public(dept, "id", "name", "code") for dept in departments]
            options["campuses"] = [public(campus, "id", "name", "code") for campus in campuses]
        return options

    async def replay_version(self, request_key: str, request_digest: str):
        version = await self.db.scalar(
            select(ArchiveVersion).where(
                ArchiveVersion.tenant_id == self.tenant_id,
                ArchiveVersion.created_by == self.user_id,
                ArchiveVersion.request_key == request_key,
            )
        )
        if version is None:
            return None
        if not await self.authorize("archive:edit", version.resource_id):
            raise HTTPException(403, "缺少档案写入授权")
        if version.request_digest != request_digest:
            raise HTTPException(409, "幂等键已用于其他请求")
        return version

    async def create_version(self, data: ArchiveVersionInput | AppendVersionInput, request_key: str, *, archive_id: int | None = None) -> ArchiveVersion:
        request_digest = digest({"archive_id": archive_id, "input": data.model_dump(mode="json")})
        replay = await self.replay_version(request_key, request_digest)
        if replay is not None:
            return replay

        try:
            async with self.db.begin_nested():
                return await self.insert_version(data, request_key, request_digest, archive_id)
        except IntegrityError as exc:
            # A concurrent insert can commit the same request while this one waits.
            replay = await self.replay_version(request_key, request_digest)
            if replay is not None:
                return replay
            raise HTTPException(409, "档案版本或关联对象已变化，请重试") from exc

    async def insert_version(self, data: ArchiveVersionInput, request_key: str, request_digest: str, archive_id: int | None):
        if archive_id is None:
            archive = Archive(tenant_id=self.tenant_id)
            self.db.add(archive)
            await self.db.flush()
            archive_id = archive.id
            version_no = 1
        else:
            await self.require_base_version(archive_id, data.base_version_id)
            await self.db.execute(select(Archive.id).where(Archive.tenant_id == self.tenant_id, Archive.id == archive_id).with_for_update())
            # The base can have lost access while this request was waiting.
            await self.require_base_version(archive_id, data.base_version_id)
            max_version = await self.db.scalar(
                select(func.max(ArchiveVersion.version_no)).where(
                    ArchiveVersion.tenant_id == self.tenant_id,
                    ArchiveVersion.archive_id == archive_id,
                )
            )
            version_no = (max_version or 0) + 1

        await self.scoped(ArchiveDirectory, data.directory_id)
        await self.scoped(ArchiveCategory, data.category_id)
        department = await self.department(data.owner_dept_id)
        campuses = (
            (await self.db.scalars(select(Campus).where(Campus.tenant_id == self.tenant_id, Campus.id.in_(data.campus_ids), Campus.active.is_(True)).order_by(Campus.id))).all()
            if data.campus_ids
            else []
        )
        if len(campuses) != len(data.campus_ids):
            raise HTTPException(404, "未找到可用的院区")
        if data.responsible_user_id is not None:
            await self.user(data.responsible_user_id)
        resource = Resource(
            tenant_id=self.tenant_id,
            kind="archive",
            key=uuid4().hex,
            name=data.title,
            owner_dept_id=department.id,
            classification=data.classification,
            state="draft",
            created_by=self.user_id,
        )
        self.db.add(resource)
        await self.db.flush()
        self.db.add_all(ResourceCampus(tenant_id=self.tenant_id, resource_id=resource.id, campus_id=campus.id) for campus in campuses)
        await self.db.flush()
        if not await self.authorize("archive:edit", resource.id):
            raise HTTPException(403, "缺少目标档案归属或密级的写入授权")
        version = ArchiveVersion(
            tenant_id=self.tenant_id,
            archive_id=archive_id,
            version_no=version_no,
            resource_id=resource.id,
            organisation_snapshot={
                "department": public(department, "id", "code", "name", "parent_id"),
                "campuses": [public(campus, "id", "code", "name") for campus in campuses],
            },
            created_by=self.user_id,
            created_at=utcnow(),
            request_key=request_key,
            request_digest=request_digest,
            **data.model_dump(exclude={"title", "owner_dept_id", "campus_ids", "classification"}),
        )
        self.db.add(version)
        await self.db.flush()
        self.audit("archive.version.create", version.id, archive_id=archive_id, resource_id=resource.id, version_no=version_no)
        return version

    async def require_base_version(self, archive_id: int, version_id: int):
        base = await self.db.scalar(
            select(ArchiveVersion.resource_id)
            .join(Resource, Resource.id == ArchiveVersion.resource_id)
            .where(
                ArchiveVersion.tenant_id == self.tenant_id,
                ArchiveVersion.archive_id == archive_id,
                ArchiveVersion.id == version_id,
                await self.scope_query("archive:edit", include_archived_base=True),
            )
        )
        if base is None:
            raise HTTPException(404, "未找到可用于新增版本的档案")

    async def register_original(self, version_id: int, data: ConfirmedOriginal) -> int:
        """Register the final storage object's metadata after server-side file verification."""
        result = (
            await self.db.execute(
                select(ArchiveVersion, Resource.state)
                .join(Resource, Resource.id == ArchiveVersion.resource_id)
                .where(
                    ArchiveVersion.id == version_id,
                    ArchiveVersion.tenant_id == self.tenant_id,
                    await self.scope_query("archive:edit"),
                )
                .with_for_update(of=(ArchiveVersion, Resource))
            )
        ).one_or_none()
        if result is None:
            raise HTTPException(404, "未找到可写入的档案版本")
        version, state = result
        if not await self.authorize("archive:edit", version.resource_id):
            raise HTTPException(404, "未找到可写入的档案版本")
        report_digest = await self.db.scalar(
            select(HospitalReport.sha256).where(HospitalReport.tenant_id == self.tenant_id, HospitalReport.version_id == version.id)
        )
        if report_digest is not None and (data.sha256 != report_digest or data.media_type != "text/plain"):
            raise HTTPException(409, "档案原件须与冻结报告一致")
        migration = await migration_entry(self.db, self.tenant_id, version.id)
        if migration is not None and any(getattr(data, field) != value for field, value in migration.expected["original"].items()):
            raise HTTPException(409, "档案原件须与历史迁移清单一致")
        values = data.model_dump()
        existing = await self.db.scalar(select(ArchiveObject).where(ArchiveObject.tenant_id == self.tenant_id, ArchiveObject.version_id == version.id))
        if existing is not None:
            if all(getattr(existing, field) == value for field, value in values.items()):
                return existing.id
            raise HTTPException(409, "原件已登记，需新增版本才能换件")
        if await self.draft_state(version.id, state) != "draft":
            raise HTTPException(409, "只有草稿版本可登记原件")
        original = ArchiveObject(
            tenant_id=self.tenant_id,
            version_id=version.id,
            created_at=utcnow(),
            location_digest=digest([data.bucket, data.object_key]),
            **values,
        )
        self.db.add(original)
        await self.flush()
        self.audit("archive.original.register", version.id, resource_id=version.resource_id, object_id=original.id)
        return original.id

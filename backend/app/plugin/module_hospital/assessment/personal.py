"""Personal knowledge collections over the current, authorized publication catalog."""

from fastapi import HTTPException
from sqlalchemy import and_, delete, func, or_, select
from sqlalchemy.orm import aliased

from app.api.v1.module_system.user.model import UserModel

from ..access import utcnow
from ..archive.evidence_model import EvidenceReference
from ..archive.model import ArchiveVersion
from ..model import Resource
from ..service import public
from . import knowledge
from .model import AssessmentProject, AssessmentRound, MaterialRequirement, RoundItem, Standard, StandardNode
from .personal_model import KnowledgeFavorite, KnowledgeSavedSearch, KnowledgeSubscription
from .review_model import AssessmentEvent
from .service import EVIDENCE_KIND, PAGE_SIZE, VIEW, page

PREFERENCES = {
    "favorites": KnowledgeFavorite,
    "subscriptions": KnowledgeSubscription,
    "searches": KnowledgeSavedSearch,
}


def knowledge_event_relation(event, entry):
    return and_(
        event.tenant_id == entry.tenant_id,
        event.target_kind == "knowledge",
        event.target_id == entry.target_id,
    )


class AssessmentPersonalService(knowledge.AssessmentKnowledgeService):
    def own(self, model):
        return (model.tenant_id == self.tenant_id, model.user_id == self.user_id)

    async def lock_user(self):
        await self.db.execute(
            select(UserModel.id).where(UserModel.id == self.user_id, UserModel.tenant_id == self.tenant_id).with_for_update()
        )

    async def publication_rows(self):
        """Apply project, sharing, source and lifecycle checks before pagination."""
        entry = AssessmentEvent
        release = aliased(AssessmentEvent)
        successor = aliased(AssessmentEvent)
        successor_release = aliased(AssessmentEvent)
        source = aliased(Resource)
        reference = EvidenceReference
        data = entry.snapshot
        today = knowledge.hospital_date(utcnow())
        source_view = select(Resource.id).where(await self.scope_query("archive:view")).correlate(None)
        source_search = select(Resource.id).where(await self.scope_query("archive:search")).correlate(None)
        replaced = (
            select(successor.id)
            .join(successor_release, and_(
                knowledge_event_relation(successor_release, successor),
                successor_release.action == "publish",
                successor_release.snapshot["entry_id"].as_integer() == successor.id,
            ))
            .where(
                knowledge_event_relation(successor, entry), successor.action == "submit",
                successor.snapshot["revises_id"].as_integer() == entry.id,
            )
        ).exists()
        department = await self.department_scope(Resource.owner_dept_id)
        statement = (
            self.project_rows()
            .join(entry, and_(entry.tenant_id == AssessmentProject.tenant_id, entry.target_id == AssessmentProject.id,
                              entry.target_kind == "knowledge", entry.action == "submit"))
            .join(release, and_(
                knowledge_event_relation(release, entry), release.action == "publish",
                release.snapshot["entry_id"].as_integer() == entry.id,
            ))
            .join(reference, and_(
                reference.tenant_id == entry.tenant_id, reference.id == data["evidence_id"].as_integer(),
                reference.source_version_id == data["source_version_id"].as_integer(),
                reference.target_kind == EVIDENCE_KIND, reference.status == "confirmed",
            ))
            .join(MaterialRequirement, and_(
                MaterialRequirement.tenant_id == reference.tenant_id, MaterialRequirement.id == reference.target_id,
            ))
            .join(RoundItem, and_(
                RoundItem.tenant_id == MaterialRequirement.tenant_id, RoundItem.id == MaterialRequirement.item_id,
                RoundItem.node_id == data["node_id"].as_integer(),
            ))
            .join(AssessmentRound, and_(
                AssessmentRound.tenant_id == RoundItem.tenant_id, AssessmentRound.id == RoundItem.round_id,
                AssessmentRound.project_id == AssessmentProject.id, AssessmentRound.id == data["round_id"].as_integer(),
                AssessmentRound.number == reference.target_revision,
            ))
            .join(StandardNode, and_(
                StandardNode.tenant_id == RoundItem.tenant_id, StandardNode.id == RoundItem.node_id,
                StandardNode.standard_id == AssessmentProject.standard_id, StandardNode.actionable.is_(True),
            ))
            .join(ArchiveVersion, and_(
                ArchiveVersion.tenant_id == reference.tenant_id, ArchiveVersion.id == reference.source_version_id,
            ))
            .join(source, and_(source.tenant_id == ArchiveVersion.tenant_id, source.id == ArchiveVersion.resource_id))
            .outerjoin(KnowledgeFavorite, and_(*self.own(KnowledgeFavorite), KnowledgeFavorite.entry_id == entry.id))
            .with_only_columns(
                entry, AssessmentProject.id.label("project_id"), Standard.business_type,
                Resource.name.label("project_title"), release.created_at.label("published_at"),
                ArchiveVersion.id.label("version_id"), ArchiveVersion.version_no, source.name.label("source_title"),
                reference.location, KnowledgeFavorite.id.label("favorite_id"),
            )
            .where(
                await self.scope_query(VIEW), ~replaced, data["review_due"].as_string() > today.isoformat(),
                or_(data["sharing"].as_string() == "project", and_(data["sharing"].as_string() == "department", department)),
                source.state.in_(("published", "frozen")), source.id.in_(source_view),
                or_(reference.location.is_(None), source.id.in_(source_search)),
                or_(ArchiveVersion.valid_from.is_(None), ArchiveVersion.valid_from <= today),
                or_(ArchiveVersion.valid_until.is_(None), ArchiveVersion.valid_until >= today),
            )
        )
        return statement, release, source

    @staticmethod
    def publication(row):
        entry = row[0]
        return {
            "id": entry.id, "title": entry.snapshot["title"], "round_id": entry.snapshot["round_id"], "node_id": entry.snapshot["node_id"],
            "project_id": row.project_id, "project_title": row.project_title, "business_type": row.business_type,
            "review_due": entry.snapshot["review_due"], "published_at": row.published_at, "favorite_id": row.favorite_id,
            "source": {"title": row.source_title, "version_id": row.version_id, "version_no": row.version_no, "location": row.location},
        }

    async def search_knowledge(self, filters, offset, *, subscription=False):
        query, release, source = await self.publication_rows()
        if subscription:
            query = query.join(KnowledgeSubscription, and_(
                *self.own(KnowledgeSubscription), KnowledgeSubscription.project_id == AssessmentProject.id,
                release.revision > KnowledgeSubscription.after_revision,
            ))
        if filters:
            if filters.q:
                query = query.where(or_(
                    AssessmentEvent.snapshot["title"].as_string().icontains(filters.q, autoescape=True),
                    source.name.icontains(filters.q, autoescape=True),
                ))
            if filters.business_type:
                query = query.where(Standard.business_type == filters.business_type)
            if filters.project_id:
                query = query.where(AssessmentProject.id == filters.project_id)
        rows = (await self.db.execute(query.order_by(release.id.desc()).offset(offset).limit(PAGE_SIZE + 1))).all()
        return page(rows, self.publication)

    async def list_knowledge(self, business_type, project_id, offset, gallery):
        if not gallery:
            return await super().list_knowledge(business_type, project_id, offset, gallery)
        _, resource, _ = await self.project(business_type, project_id)
        query, release, _ = await self.publication_rows()
        rows = (await self.db.execute(query.where(AssessmentProject.id == project_id)
                                     .order_by(release.id.desc()).offset(offset).limit(PAGE_SIZE + 1))).all()
        entries = page(rows, lambda row: dict(
            self.publication(row), sharing=row[0].snapshot["sharing"], evidence_id=row[0].snapshot["evidence_id"],
            revises_id=row[0].snapshot["revises_id"], status="published", feedback=[], can_review=False,
            **public(row[0], "revision", "action", "actor_id", "reason", "created_at"),
        ))
        follow = await self.db.scalar(select(KnowledgeSubscription.id).where(
            *self.own(KnowledgeSubscription), KnowledgeSubscription.project_id == project_id,
        ))
        return dict(entries, can_manage=await self.authorize(knowledge.ASSESS_MANAGE, resource.id),
                    can_review=await self.authorize(knowledge.ASSESS_REVIEW_ROUND, resource.id), subscription_id=follow)

    async def favorites(self, offset):
        own = list(await self.db.scalars(select(KnowledgeFavorite).where(
            *self.own(KnowledgeFavorite),
        ).order_by(KnowledgeFavorite.id.desc()).offset(offset).limit(PAGE_SIZE + 1)))
        visible = {}
        if own:
            query, _, _ = await self.publication_rows()
            rows = await self.db.execute(query.where(AssessmentEvent.id.in_([row.entry_id for row in own[:PAGE_SIZE]])))
            visible = {row[0].id: self.publication(row) for row in rows}
        return page(own, lambda row: dict(public(row, "id", "created_at"), entry=visible.get(row.entry_id)))

    async def add_favorite(self, entry_id):
        query, _, _ = await self.publication_rows()
        if (await self.db.execute(query.where(AssessmentEvent.id == entry_id))).one_or_none() is None:
            raise HTTPException(404, "未找到可收藏的知识版本")
        await self.lock_user()
        prior = await self.db.scalar(select(KnowledgeFavorite).where(*self.own(KnowledgeFavorite), KnowledgeFavorite.entry_id == entry_id))
        if prior is None:
            prior = KnowledgeFavorite(tenant_id=self.tenant_id, user_id=self.user_id, entry_id=entry_id, created_at=utcnow())
            self.db.add(prior)
            await self.flush()
            self.audit("knowledge.favorite.create", prior.id)
        return public(prior, "id", "created_at")

    async def subscriptions(self, offset):
        own = list(await self.db.scalars(select(KnowledgeSubscription).where(
            *self.own(KnowledgeSubscription),
        ).order_by(KnowledgeSubscription.id.desc()).offset(offset).limit(PAGE_SIZE + 1)))
        visible = {}
        if own:
            rows = await self.db.execute(self.project_rows().where(
                await self.scope_query(VIEW), AssessmentProject.id.in_([row.project_id for row in own[:PAGE_SIZE]]),
            ).with_only_columns(AssessmentProject.id, Resource.name, Standard.business_type))
            visible = {row.id: {"id": row.id, "title": row.name, "business_type": row.business_type} for row in rows}
        return page(own, lambda row: dict(public(row, "id", "created_at"), project=visible.get(row.project_id)))

    async def require_project(self, project_id, business_type=None):
        query = self.project_rows().where(AssessmentProject.id == project_id, await self.scope_query(VIEW)).with_only_columns(Standard.business_type)
        if business_type:
            query = query.where(Standard.business_type == business_type)
        current_type = await self.db.scalar(query)
        if not current_type:
            raise HTTPException(404, "未找到可查看的知识项目")
        return current_type

    async def add_subscription(self, project_id):
        business_type = await self.require_project(project_id)
        await self.project(business_type, project_id, lock=True)
        await self.lock_user()
        prior = await self.db.scalar(select(KnowledgeSubscription).where(
            *self.own(KnowledgeSubscription), KnowledgeSubscription.project_id == project_id,
        ))
        if prior is None:
            baseline = await self.db.scalar(
                self.events("knowledge", project_id).with_only_columns(func.max(AssessmentEvent.revision))
            )
            prior = KnowledgeSubscription(tenant_id=self.tenant_id, user_id=self.user_id, project_id=project_id,
                                          after_revision=baseline or 0, created_at=utcnow())
            self.db.add(prior)
            await self.flush()
            self.audit("knowledge.subscription.create", prior.id)
        return public(prior, "id", "created_at")

    async def saved_searches(self, offset):
        rows = list(await self.db.scalars(select(KnowledgeSavedSearch).where(
            *self.own(KnowledgeSavedSearch),
        ).order_by(KnowledgeSavedSearch.id.desc()).offset(offset).limit(PAGE_SIZE + 1)))
        return page(rows, lambda row: public(row, "id", "name", "filters", "created_at"))

    async def add_saved_search(self, data):
        if data.filters.project_id:
            await self.require_project(data.filters.project_id, data.filters.business_type)
        await self.lock_user()
        key = data.name.casefold()
        filters = data.filters.model_dump(mode="json")
        row = await self.db.scalar(select(KnowledgeSavedSearch).where(
            *self.own(KnowledgeSavedSearch), KnowledgeSavedSearch.name_key == key,
        ))
        if row is None:
            row = KnowledgeSavedSearch(tenant_id=self.tenant_id, user_id=self.user_id, name=data.name,
                                       name_key=key, filters=filters, created_at=utcnow())
            self.db.add(row)
            await self.flush()
            self.audit("knowledge.search.create", row.id)
        elif row.filters != filters:
            raise HTTPException(409, "常用检索名称已存在，请使用其他名称")
        return public(row, "id", "name", "filters", "created_at")

    async def remove_preference(self, kind, record_id):
        model = PREFERENCES[kind]
        await self.lock_user()
        removed = await self.db.scalar(delete(model).where(*self.own(model), model.id == record_id).returning(model.id))
        if removed is not None:
            self.audit("knowledge.preference.remove", record_id, kind=kind)
        return {}

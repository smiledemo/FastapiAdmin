"""Independent confirmation of cross-standard clause mappings."""

from fastapi import HTTPException
from pydantic import Field, PositiveInt

from ..access import ASSESS_MANAGE, ASSESS_REVIEW_ROUND
from ..service import public
from .dossier import AssessmentDossierService
from .model import StandardNode
from .review import event_view
from .review_model import AssessmentEvent
from .schema import Input
from .service import PAGE_SIZE, standard_data


class MappingPair(Input):
    left: PositiveInt
    right: PositiveInt


class MappingProposal(Input):
    other_project_id: PositiveInt
    pairs: list[MappingPair] = Field(min_length=1, max_length=1500)
    reason: str = Field(min_length=1, max_length=500)


class MappingConfirmation(Input):
    reason: str = Field(min_length=1, max_length=500)


class AssessmentMappingService(AssessmentDossierService):
    async def mapped_nodes(self, standard, ids):
        rows = await self.db.scalars(self.node_query(standard).where(StandardNode.actionable.is_(True), StandardNode.id.in_(ids)))
        return {row.id: row for row in rows}

    async def propose_mapping(self, business_type, project_id, data):
        _, _, left = await self.project(business_type, project_id, ASSESS_MANAGE, lock=True)
        _, _, right = await self.project(business_type, data.other_project_id, ASSESS_MANAGE)
        if left.id == right.id:
            raise HTTPException(422, "仅不同版本的标准需要条款映射")
        left_ids = {pair.left for pair in data.pairs}
        right_ids = {pair.right for pair in data.pairs}
        if len(left_ids) != len(data.pairs) or len(right_ids) != len(data.pairs):
            raise HTTPException(422, "每个条款只可匹配一次")
        if set(await self.mapped_nodes(left, left_ids)) != left_ids or set(await self.mapped_nodes(right, right_ids)) != right_ids:
            raise HTTPException(422, "映射包含不属于指定标准的条款")
        return await self.append_project_event(
            "mapping",
            project_id,
            "propose",
            data.reason,
            {
                "other_project_id": data.other_project_id,
                "left_standard_id": left.id,
                "right_standard_id": right.id,
                "pairs": [pair.model_dump() for pair in data.pairs],
            },
        )

    async def mapping_proposal(self, project_id, mapping_id):
        row = await self.db.scalar(
            self.events("mapping", project_id).where(
                AssessmentEvent.id == mapping_id,
                AssessmentEvent.action == "propose",
            )
        )
        if row is None:
            raise HTTPException(404, "未找到标准映射")
        return row

    async def list_mappings(self, business_type, project_id, offset):
        await self.project(business_type, project_id)
        query = self.events("mapping", project_id).where(AssessmentEvent.action == "propose")
        rows = list(await self.db.scalars(query.order_by(AssessmentEvent.revision.desc()).offset(offset).limit(PAGE_SIZE + 1)))
        visible = []
        for row in rows[:PAGE_SIZE]:
            try:
                _, resource, version = await self.project(business_type, row.snapshot["other_project_id"])
            except HTTPException as exc:
                if exc.status_code != 404:
                    raise
                continue
            visible.append(
                {
                    "id": row.id,
                    "other_project_id": row.snapshot["other_project_id"],
                    "title": resource.name,
                    "version": version.version,
                }
            )
        return {"items": visible, "has_more": len(rows) > PAGE_SIZE}

    async def mapping_detail(self, business_type, project_id, mapping_id):
        _, resource, left = await self.project(business_type, project_id)
        proposal = await self.mapping_proposal(project_id, mapping_id)
        other_id = proposal.snapshot["other_project_id"]
        _, other_resource, right = await self.project(business_type, other_id)
        confirmation = await self.mapping_confirmation(project_id, mapping_id)
        pairs = proposal.snapshot["pairs"]
        left_nodes = await self.mapped_nodes(left, {pair["left"] for pair in pairs})
        right_nodes = await self.mapped_nodes(right, {pair["right"] for pair in pairs})
        return {
            **event_view(proposal),
            "other_project_id": other_id,
            "left_standard": standard_data(left),
            "right_standard": standard_data(right),
            "pairs": [{"left": public(left_nodes[pair["left"]], "id", "code", "title"), "right": public(right_nodes[pair["right"]], "id", "code", "title")} for pair in pairs],
            "confirmation": event_view(confirmation) if confirmation else None,
            "can_confirm": confirmation is None
            and proposal.actor_id != self.user_id
            and await self.authorize(ASSESS_REVIEW_ROUND, resource.id)
            and await self.authorize(ASSESS_REVIEW_ROUND, other_resource.id),
        }

    async def mapping_confirmation(self, project_id, mapping_id):
        return await self.db.scalar(
            self.events("mapping", project_id).where(
                AssessmentEvent.action == "confirm",
                AssessmentEvent.snapshot["proposal_id"].as_integer() == mapping_id,
            )
        )

    async def confirm_mapping(self, business_type, project_id, mapping_id, data):
        await self.project(business_type, project_id, ASSESS_REVIEW_ROUND, lock=True)
        proposal = await self.mapping_proposal(project_id, mapping_id)
        await self.project(business_type, proposal.snapshot["other_project_id"], ASSESS_REVIEW_ROUND)
        if proposal.actor_id == self.user_id:
            raise HTTPException(403, "标准映射须由另一位院级复核人确认")
        prior = await self.mapping_confirmation(project_id, mapping_id)
        if prior:
            return event_view(prior)
        return await self.append_project_event("mapping", project_id, "confirm", data.reason, {"proposal_id": proposal.id})

    async def mapped_report(self, business_type, project_id, mapping_id, left_round_id, right_round_id, offset):
        left_project, _, left = await self.project(business_type, project_id)
        proposal = await self.mapping_proposal(project_id, mapping_id)
        right_project, _, right = await self.project(business_type, proposal.snapshot["other_project_id"])
        confirmation = await self.mapping_confirmation(project_id, proposal.id)
        if confirmation is None:
            raise HTTPException(409, "标准映射须通过独立复核")
        sides = [
            await self.finalized(left_project, left_round_id),
            await self.finalized(right_project, right_round_id),
        ]
        pairs = [
            pair
            for pair in proposal.snapshot["pairs"]
            if (sides[0][0].scope_node_ids is None or pair["left"] in sides[0][0].scope_node_ids) and (sides[1][0].scope_node_ids is None or pair["right"] in sides[1][0].scope_node_ids)
        ]
        selected = pairs[offset : offset + PAGE_SIZE]
        node_maps = [await self.mapped_nodes(standard, {pair[key] for pair in selected}) for standard, key in ((left, "left"), (right, "right"))]
        if len(node_maps[0]) != len(selected) or len(node_maps[1]) != len(selected):
            raise HTTPException(409, "标准映射引用的条款已不可用")
        entries = [{entry["node_id"]: entry["submission_id"] for entry in submit.snapshot["entries"]} for _, _, submit in sides]
        event_ids = [entry[pair[key]] for pair in selected for key, entry in zip(("left", "right"), entries, strict=True) if pair[key] in entry]
        events = {row.id: row for row in await self.load_frozen_items(event_ids)}
        items = []
        for pair in selected:
            row = {}
            for key, index in (("left", 0), ("right", 1)):
                node_id = pair[key]
                event = events.get(entries[index].get(node_id))
                row[key] = dict(
                    public(node_maps[index][node_id], "id", "code", "title"),
                    conclusion=event.snapshot["conclusion"] if event else None,
                    submission_id=event.id if event else None,
                )
            row["change"] = (
                "unassessed"
                if not row["left"]["submission_id"] or not row["right"]["submission_id"]
                else "not_applicable"
                if "not_applicable" in (row["left"]["conclusion"], row["right"]["conclusion"])
                else "incomparable"
            )
            items.append(row)
        return {
            "mapping_id": proposal.id,
            "mapping_confirmation_id": confirmation.id,
            "standards": [standard_data(left), standard_data(right)],
            "rounds": [dict(self.round_data(round_row), project_id=round_row.project_id, approval_id=approval.id) for round_row, approval, _ in sides],
            "has_more": len(pairs) > offset + PAGE_SIZE,
            "items": items,
        }

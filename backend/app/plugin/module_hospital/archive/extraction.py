"""Resource-scoped queue and append-only proofreading revisions."""

from fastapi import HTTPException
from sqlalchemy import distinct, func, select

from ..access import utcnow
from ..model import Resource
from ..service import public
from .extraction_schema import IMAGE_TYPES, PDF, SUPPORTED_TYPES, ExtractionInput, ProofreadInput
from .files import ArchiveFileService
from .model import ArchiveExtraction, ArchiveObject, ArchiveProofread, ArchiveVersion


class ArchiveExtractionService(ArchiveFileService):
    async def context(self, resource_id, *, locked=False):
        can_edit = locked or await self.authorize("archive:edit", resource_id)
        version, state = await self.resource_version(resource_id, "archive:edit" if can_edit else "archive:view", locked=locked)
        if not await self.authorize("archive:view", resource_id):
            raise HTTPException(404, "未找到可校对的档案版本")
        if not can_edit and not await self.can_read_workflow_extraction(version.id, resource_id):
            raise HTTPException(404, "未找到可校对的档案版本")
        original = await self.original(version.id)
        job = await self.db.scalar(select(ArchiveExtraction).where(ArchiveExtraction.tenant_id == self.tenant_id, ArchiveExtraction.version_id == version.id))
        return version, await self.draft_state(version.id, state), original, job

    async def status(self, resource_id):
        version, state, original, job = await self.context(resource_id)
        duplicate = False
        if original:
            duplicate = bool(
                await self.db.scalar(
                    select(ArchiveObject.id)
                    .join(ArchiveVersion, ArchiveVersion.id == ArchiveObject.version_id)
                    .join(Resource, Resource.id == ArchiveVersion.resource_id)
                    .where(
                        ArchiveObject.tenant_id == self.tenant_id,
                        ArchiveVersion.tenant_id == self.tenant_id,
                        ArchiveVersion.archive_id != version.archive_id,
                        ArchiveObject.sha256 == original.sha256,
                        await self.scope_query("archive:view"),
                    )
                    .limit(1)
                )
            )
        return dict(
            await self.summary(job),
            can_start=state == "draft" and original is not None and original.media_type in SUPPORTED_TYPES,
            can_review=state == "draft",
            can_preview=await self.authorize("archive:preview", resource_id),
            can_set_expected=bool(original and original.media_type in {PDF, *IMAGE_TYPES}),
            suggested_pages=(original.scan_output_pages or None) if original else None,
            duplicate_original=duplicate,
        )

    async def summary(self, job):
        if job is None:
            return {"status": "idle", "reviewed_pages": 0}
        reviewed = await self.db.scalar(
            select(func.count(distinct(ArchiveProofread.page_number))).where(
                ArchiveProofread.tenant_id == self.tenant_id,
                ArchiveProofread.extraction_id == job.id,
            )
        )
        result = job.result or {}
        return dict(
            public(job, "id", "status", "attempt", "expected_pages", "error_code", "updated_at"),
            page_count=result.get("page_count", 0),
            reviewed_pages=reviewed,
            warnings=result.get("warnings", []),
            pages=[{"number": page["number"], "label": page["label"], "flagged": bool(page["warnings"])} for page in result.get("pages", [])],
        )

    async def start(self, resource_id, data: ExtractionInput):
        version, state, original, job = await self.context(resource_id, locked=True)
        if state != "draft" or original is None:
            raise HTTPException(409, "只有已登记原件的草稿可提交识别")
        if original.media_type not in SUPPORTED_TYPES:
            raise HTTPException(422, "该文件类型暂不支持档案识别")
        expected = data.expected_pages
        if expected is not None and original.media_type not in {PDF, *IMAGE_TYPES}:
            raise HTTPException(422, "仅 PDF 和图片支持填写预期页数")
        if job is None:
            if data.retry_attempt is not None:
                raise HTTPException(409, "识别任务已变化，请刷新")
            job = ArchiveExtraction(
                tenant_id=self.tenant_id,
                version_id=version.id,
                original_id=original.id,
                requested_by=self.user_id,
                status="queued",
                expected_pages=expected or original.scan_output_pages or None,
                attempt=1,
                claims=0,
                updated_at=utcnow(),
            )
            self.db.add(job)
        elif job.status == "failed" and data.retry_attempt == job.attempt:
            job.requested_by = self.user_id
            job.expected_pages = expected if expected is not None else job.expected_pages
            job.attempt += 1
            job.claims = 0
            job.status = "queued"
            job.error_code = None
            job.updated_at = utcnow()
        else:
            return await self.summary(job)
        await self.flush()
        self.audit("archive.extraction.queue", resource_id, extraction_id=job.id, attempt=job.attempt)
        return await self.summary(job)

    async def page_and_review(self, job, page_number, revision=None):
        if job is None or job.status != "ready":
            raise HTTPException(409, "档案识别结果尚未就绪")
        if not 1 <= page_number <= job.result["page_count"]:
            raise HTTPException(404, "未找到识别页")
        page = job.result["pages"][page_number - 1]
        reviews = select(ArchiveProofread).where(
            ArchiveProofread.tenant_id == self.tenant_id,
            ArchiveProofread.extraction_id == job.id,
            ArchiveProofread.page_number == page_number,
        )
        if revision is not None:
            reviews = reviews.where(ArchiveProofread.revision == revision)
        review = await self.db.scalar(reviews.order_by(ArchiveProofread.revision.desc()).limit(1))
        if revision is not None and review is None:
            raise HTTPException(404, "未找到该校对修订")
        return page, review

    async def page(self, resource_id, page_number, revision=None):
        _, state, _, job = await self.context(resource_id)
        page, review = await self.page_and_review(job, page_number, revision)
        return {"page": page, "review": self.review_metadata(review), "can_review": state == "draft" and revision is None}

    @staticmethod
    def review_metadata(review):
        if review is None:
            return None
        return dict(public(review, "revision", "editor_id", "reviewed_at"), **review.content)

    async def save_page(self, resource_id, page_number, data: ProofreadInput):
        version, state, _, job = await self.context(resource_id, locked=True)
        if state != "draft":
            raise HTTPException(409, "只有草稿档案可保存校对")
        page, latest = await self.page_and_review(job, page_number)
        if len(data.fragments) != len(page["fragments"]):
            raise HTTPException(409, "识别片段已变化，请刷新")
        current = latest.revision if latest else 0
        content = data.model_dump(exclude={"revision"})
        if latest and latest.content == content and data.revision in {current, current - 1}:
            return self.review_metadata(latest)
        if data.revision != current:
            raise HTTPException(409, "该页已由他人修改，请重新加载后校对")
        review = ArchiveProofread(
            tenant_id=self.tenant_id,
            extraction_id=job.id,
            page_number=page_number,
            revision=current + 1,
            editor_id=self.user_id,
            reviewed_at=utcnow(),
            content=content,
        )
        self.db.add(review)
        await self.flush()
        self.audit(
            "archive.proofread.save",
            resource_id,
            version_id=version.id,
            extraction_id=job.id,
            page=page_number,
            revision=review.revision,
        )
        return self.review_metadata(review)

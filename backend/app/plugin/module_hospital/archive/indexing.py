"""Version-bound knowledge chunks derived from the approved proofreading snapshot."""

from unicodedata import normalize as unicode_normalize

from sqlalchemy import delete, select, tuple_

from ..access import utcnow
from .index_model import ArchiveIndex, ArchiveKnowledgeChunk
from .model import ArchiveApproval, ArchiveExtraction, ArchiveProofread
from .service import digest

CHUNK_SIZE = 900
CHUNK_OVERLAP = 80
MAX_CHUNKS = 6000


class IndexSourceError(ValueError):
    pass


def normalized_text(value):
    return unicode_normalize("NFKC", value).casefold()


async def version_index(db, version):
    return await db.scalar(select(ArchiveIndex).where(ArchiveIndex.tenant_id == version.tenant_id, ArchiveIndex.version_id == version.id))


async def queue_index(db, version, approval_id, *, rebuild=False):
    row = await version_index(db, version)
    if row is None:
        row = ArchiveIndex(
            tenant_id=version.tenant_id,
            version_id=version.id,
            approval_id=approval_id,
            status="queued",
            chunk_count=0,
            projection="pending",
            projected_ordinal=0,
            projection_error=False,
            updated_at=utcnow(),
        )
        db.add(row)
    elif rebuild or row.approval_id != approval_id:
        row.approval_id = approval_id
        row.status = "queued"
        row.error_code = None
        row.chunk_count = 0
        row.projection = "pending"
        row.projected_ordinal = 0
        row.projection_error = False
        row.retry_at = None
        row.updated_at = utcnow()
    return row


async def remove_sql_chunks(db, row):
    await db.execute(delete(ArchiveKnowledgeChunk).where(ArchiveKnowledgeChunk.tenant_id == row.tenant_id, ArchiveKnowledgeChunk.index_id == row.id))


async def withdraw_index(db, version):
    row = await version_index(db, version)
    if row is not None and row.status != "withdrawn":
        await remove_sql_chunks(db, row)
        row.status = "withdrawn"
        row.error_code = None
        row.chunk_count = 0
        row.projection = "remove_pending"
        row.retry_at = None
        row.projection_error = False
        row.updated_at = utcnow()


def page_sections(content):
    yield "body", "\n".join(content["fragments"])
    for number, table in enumerate(content["tables"], 1):
        yield f"table:{number}", "\n".join(" │ ".join(cells) for cells in table)
    yield "supplement", content.get("supplement", "")


def windows(text):
    start = 0
    while start < len(text):
        end = min(start + CHUNK_SIZE, len(text))
        if end < len(text):
            boundary = max(text.rfind(char, start + CHUNK_SIZE // 2, end) for char in "\n。； ")
            if boundary >= 0:
                end = boundary + 1
        content = text[start:end]
        if content.strip():
            yield start, end, content
        if end == len(text):
            break
        start = end - CHUNK_OVERLAP


async def snapshot_chunks(db, index):
    approval = await db.scalar(
        select(ArchiveApproval).where(
            ArchiveApproval.id == index.approval_id,
            ArchiveApproval.tenant_id == index.tenant_id,
            ArchiveApproval.version_id == index.version_id,
            ArchiveApproval.status == "approved",
        )
    )
    if approval is None or not approval.snapshot or digest(approval.snapshot) != approval.snapshot_digest:
        raise IndexSourceError("invalid_approval")
    snapshot = approval.snapshot
    if snapshot.get("version") != index.version_id or snapshot.get("original") != approval.original_id:
        raise IndexSourceError("invalid_approval")
    if not snapshot.get("extraction"):
        if snapshot.get("proofread"):
            raise IndexSourceError("invalid_approval")
        return []
    job = await db.scalar(
        select(ArchiveExtraction).where(
            ArchiveExtraction.id == snapshot["extraction"],
            ArchiveExtraction.tenant_id == index.tenant_id,
            ArchiveExtraction.version_id == index.version_id,
            ArchiveExtraction.original_id == approval.original_id,
            ArchiveExtraction.status == "ready",
        )
    )
    plan = [tuple(pair) for pair in snapshot.get("proofread", [])]
    pages = (job.result or {}).get("pages", []) if job else []
    if not plan or [number for number, _ in plan] != [page["number"] for page in pages]:
        raise IndexSourceError("invalid_proofread")
    reviews = (
        await db.scalars(
            select(ArchiveProofread).where(
                ArchiveProofread.tenant_id == index.tenant_id,
                ArchiveProofread.extraction_id == job.id,
                tuple_(ArchiveProofread.page_number, ArchiveProofread.revision).in_(plan),
            )
        )
    ).all()
    revisions = {(review.page_number, review.revision): review for review in reviews}
    if len(revisions) != len(plan):
        raise IndexSourceError("missing_proofread")
    chunks = []
    for page, (number, revision) in zip(pages, plan, strict=True):
        review = revisions[(number, revision)]
        for section, text in page_sections(review.content):
            text = text.replace("\x00", "\ufffd")
            for start, end, content in windows(text):
                if len(chunks) >= MAX_CHUNKS:
                    raise IndexSourceError("chunk_limit")
                chunks.append(
                    ArchiveKnowledgeChunk(
                        tenant_id=index.tenant_id,
                        index_id=index.id,
                        ordinal=len(chunks) + 1,
                        chunk_key=digest([index.tenant_id, index.version_id, index.approval_id, number, revision, section, start, content])[:40],
                        page_number=number,
                        page_label=page["label"][:200],
                        review_revision=revision,
                        section=section,
                        start_offset=start,
                        end_offset=end,
                        content=content,
                        normalized=normalized_text(content),
                    )
                )
    return chunks

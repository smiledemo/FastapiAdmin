"""Freeze the report text and hand it to the standard archive review workflow."""

from decimal import Decimal
from hashlib import sha256
from textwrap import wrap
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import and_, select

from ..access import SUBMISSION_REVIEW, utcnow
from ..archive.extraction_schema import MAX_FRAGMENT_CHARS, MAX_FRAGMENTS, ExtractionInput
from ..archive.model import ArchiveObject, ArchiveUpload, ArchiveVersion
from ..archive.schema import ArchiveVersionInput, UploadInput
from ..archive.service import digest
from ..metric.formal import FormalMetrics
from ..model import Resource
from .model import HospitalReport, ReportMetricRun
from .reconciliation import ReconciliationReport, report_lines
from .schema import PERIOD_LABELS, windows
from .statistics import Rate, ReportStatistics


def comparison(current, base):
    if base is None:
        return "无可用正式运行"
    if base["value"] is None:
        return "不可比（基期数值受保护或为空）"
    if any(current[key] != base[key] for key in ("version_id", "mapping_sha256", "unit")):
        return f"不可比（口径或统计组织有变，运行 #{base['run_id']}）"
    value = Decimal(current["value"]) - Decimal(base["value"])
    return f"{value:+f} {current['unit']}（差值，基期运行 #{base['run_id']}）"


def change(current, base):
    if isinstance(current, Rate):
        if not current.total or not base.total:
            return "无可比分母"
        points = 100 * (current.count / current.total - base.count / base.total)
        return f"{points:+.1f} 个百分点"
    return f"{current - base:+d}"


def report_text(data, lines):
    for title, content in (("优势", data.advantages), ("问题", data.problems), ("整改建议", data.recommendations)):
        lines.extend(["", title, *(wrap(content, width=350) or ["（未填写）"])])
    lines = [line for entry in lines for line in entry.splitlines() or [""]]
    if len(lines) > MAX_FRAGMENTS or any(len(line) > MAX_FRAGMENT_CHARS for line in lines):
        raise HTTPException(422, "报告超出档案校对容量，请缩小统计范围")
    return "\n".join(lines) + "\n"


class ReportService(ReportStatistics):
    async def formal_lines(self, data, periods):
        readings, before = await FormalMetrics(self.db, self.tenant_id, self.user_id).readings(
            data.classification, data.cutoff, organisation=(data.owner_dept_id, data.campus_id), windows=periods, limit=400, include_protected=True,
        )
        if before is not None:
            raise HTTPException(422, "正式运行来源超过 400 条，请缩小统计范围")
        by_window = {}
        for reading in sorted(readings.values(), key=lambda row: (row["sealed_at"], row["run_id"]), reverse=True):
            window = reading["starts_on"], reading["ends_on"]
            by_window.setdefault(window, {}).setdefault(reading["code"], reading)
        current, previous, annual = (by_window.get(tuple(day.isoformat() for day in window), {}) for window in periods)
        lines = ["", "正式指标趋势（期间完全匹配，采用各期最新封账且在报告数据截止范围内的运行）"]
        run_ids = set()
        for code, row in sorted(current.items()):
            if row["value"] is None:
                lines.append(f"{code} · {row['name']} · 本期数值受保护或为空，无法比较")
                continue
            lines.append(f"{code} · {row['name']} · {row['value']} {row['unit']}")
            lines.append(f"环比 {comparison(row, previous.get(code))} · 同比 {comparison(row, annual.get(code))}")
            for label, source in (("本期", row), ("上期", previous.get(code)), ("同期", annual.get(code))):
                if source is None or source["value"] is None:
                    continue
                run_ids.add(source["run_id"])
                lines.extend([
                    f"{label} {source['value']} {source['unit']} · 分子 {source['numerator']} · 分母 {source['denominator'] if source['denominator'] is not None else '不适用'}",
                    f"运行 #{source['run_id']} · 批次 #{source['batch_id']} · 快照 #{source['snapshot_id']} · 口径第 {source['version_number']} 版（#{source['version_id']}）",
                    f"数据截止 {source['cutoff']} · 封账 {source['sealed_at']}",
                    f"快照 SHA-256 {source['sha256']}",
                ])
        if not current:
            lines.append("本期没有与期间及组织范围匹配、可披露的正式运行。")
        return lines, run_ids

    async def render(self, data, version_id):
        periods = windows(data.period, data.anchor, data.through)
        lag = data.cutoff - periods[0][1]
        captured_at = utcnow()
        lines = [
            data.title, PERIOD_LABELS[data.period], f"生成时间 {captured_at.isoformat()}Z",
            f"归属科室 #{data.owner_dept_id} · 校区 {data.campus_id or '未指定'} · 密级 {data.classification}",
            f"数据截止日 {data.cutoff}（北京时间）",
            "统计范围为制表账号可见、归属匹配且在报告密级内的业务记录。基期按相同截止滞后天数计算。",
            "档案分母为期间已有登记的首版档案，未登记的材料无记录。档案复核和借阅按保管授权统计。",
            "完成率分母为期间新增任务。逾期使用生成时已登记的期限和期末结案记录，历史改期限可能改变重算结果。",
            "当前已作废或已失去访问权限的来源不进入本次统计。报告保存时固定数值和来源。",
        ]
        statistics = []
        for label, window in zip(("本期", "环比基期", "同比基期"), periods, strict=True):
            effective_cutoff = window[1] + lag
            figures, sources = await self.statistics(data, window, effective_cutoff, captured_at, version_id)
            statistics.append(figures)
            lines.extend(["", f"{label} {window[0]} 至 {window[1]} · 数据截止 {effective_cutoff}"])
            lines.extend(f"{key}  {value}" for key, value in figures.items())
            for kind, ids in sources.items():
                if ids:
                    lines.extend(wrap(f"{kind}编号  " + ", ".join(map(str, sorted(ids))), width=350))
        current, previous, annual = statistics
        lines.extend(["", "业务统计趋势（本期减基期）"])
        lines.extend(
            f"{key} · 环比 {change(value, previous[key])} · 同比 {change(value, annual[key])}"
            for key, value in current.items() if isinstance(value, (int, Rate))
        )
        formal_lines, run_ids = await self.formal_lines(data, periods)
        lines.extend(formal_lines)
        return report_text(data, lines), run_ids

    async def list_reports(self, offset):
        rows = (await self.db.execute(
            select(HospitalReport.version_id, Resource.name, Resource.state, ArchiveVersion.created_by, ArchiveObject.id, await self.scope_query("archive:edit"))
            .join(ArchiveVersion, ArchiveVersion.id == HospitalReport.version_id)
            .join(Resource, Resource.id == ArchiveVersion.resource_id)
            .outerjoin(ArchiveObject, and_(ArchiveObject.tenant_id == ArchiveVersion.tenant_id, ArchiveObject.version_id == ArchiveVersion.id))
            .where(HospitalReport.tenant_id == self.tenant_id, await self.scope_query("archive:view"))
            .order_by(HospitalReport.id.desc()).offset(offset).limit(51)
        )).all()
        return {
            "items": [
                {"version_id": version, "title": title, "state": state, "can_attach": author == self.user_id and state == "draft" and original is None and bool(may_edit)}
                for version, title, state, author, original, may_edit in rows[:50]
            ],
            "has_more": len(rows) > 50,
            "can_reconcile": await self.can_manage(SUBMISSION_REVIEW),
        }

    async def prepare(self, data, key):
        reconciliation = data.reconciliation_submission_id
        if reconciliation is not None:
            await self.require(SUBMISSION_REVIEW)
        # Preserve requests saved before the optional reconciliation template was introduced.
        exclude = {"reconciliation_submission_id"} if reconciliation is None else set()
        report_digest = digest(data.model_dump(mode="json", exclude=exclude))
        version = await self.create_version(
            ArchiveVersionInput(
                title=data.title, directory_id=data.directory_id, category_id=data.category_id,
                owner_dept_id=data.owner_dept_id, campus_ids=[data.campus_id] if data.campus_id else [],
                classification=data.classification, formed_on=data.cutoff, responsible_user_id=self.user_id,
            ),
            "report:" + digest(key),
        )
        await self.resource_version(version.resource_id, "archive:view", locked=True)
        prior = await self.db.scalar(select(HospitalReport).where(HospitalReport.tenant_id == self.tenant_id, HospitalReport.version_id == version.id))
        if prior:
            if prior.request_digest != report_digest:
                raise HTTPException(409, "该请求已用于其他报告")
            return {"version_id": version.id}
        snapshot = None
        if reconciliation is None:
            body, run_ids = await self.render(data, version.id)
        else:
            service = ReconciliationReport(self.db, self.tenant_id, self.user_id)
            snapshot = await service.capture(data, windows(data.period, data.anchor, data.through)[0])
            header = [
                data.title, PERIOD_LABELS[data.period], f"生成时间 {utcnow().isoformat()}Z",
                f"归档归属科室 #{data.owner_dept_id} · 校区 {data.campus_id or '未指定'} · 密级 {data.classification}",
            ]
            body, run_ids = report_text(data, header + report_lines(snapshot)), set()
        content = body.encode()
        checksum = sha256(content).hexdigest()
        upload = await self.stage(version.resource_id, checksum, content)
        self.db.add(HospitalReport(
            tenant_id=self.tenant_id, version_id=version.id, request_digest=report_digest,
            body=body, sha256=checksum, upload_token=upload.token, reconciliation_snapshot=snapshot,
        ))
        self.db.add_all([
            ReportMetricRun(tenant_id=self.tenant_id, version_id=version.id, run_id=run_id)
            for run_id in sorted(run_ids)
        ])
        self.audit("report.prepare", version.id, sha256=checksum, cutoff=data.cutoff.isoformat())
        return {"version_id": version.id}

    async def stage(self, resource_id, checksum, content):
        return await self.begin_upload(
            resource_id, UploadInput(sha256=checksum, byte_size=len(content), media_type="text/plain"), "report-upload:" + uuid4().hex,
        )

    async def attach(self, version_id):
        version = await self.scoped(ArchiveVersion, version_id, ArchiveVersion.created_by == self.user_id)
        await self.resource_version(version.resource_id, "archive:view", locked=True)
        report = await self.db.scalar(select(HospitalReport).where(HospitalReport.tenant_id == self.tenant_id, HospitalReport.version_id == version_id))
        if report is None:
            raise HTTPException(404, "未找到本人生成的报告")
        original = await self.original(version_id)
        if original is not None:
            if original.sha256 != report.sha256:
                raise HTTPException(409, "档案原件与冻结报告不符")
            return {"version_id": version_id, "ready": True}
        content = report.body.encode()
        if sha256(content).hexdigest() != report.sha256:
            raise HTTPException(409, "冻结报告校验失败")
        upload = await self.db.scalar(select(ArchiveUpload).where(
            ArchiveUpload.tenant_id == self.tenant_id, ArchiveUpload.resource_id == version.resource_id,
            ArchiveUpload.user_id == self.user_id, ArchiveUpload.token == report.upload_token,
        ))
        if upload is None or upload.expires_at <= utcnow():
            upload = await self.stage(version.resource_id, report.sha256, content)
            report.upload_token = upload.token
            return {"version_id": version_id, "ready": False}

        async def chunks():
            yield content

        await self.put_upload(version.resource_id, upload.token, chunks())
        await self.confirm_upload(version.resource_id, upload.token)
        await self.start(version.resource_id, ExtractionInput())
        self.audit("report.attach", version_id, sha256=report.sha256)
        return {"version_id": version_id, "ready": True}

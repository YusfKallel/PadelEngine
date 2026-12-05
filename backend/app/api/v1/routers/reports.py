"""Reports endpoints — daily/weekly/monthly club reports and PDF generation."""
from __future__ import annotations

import calendar
from datetime import timezone, datetime, timedelta

from fastapi import APIRouter, HTTPException, BackgroundTasks
from pydantic import BaseModel

from app.core.dependencies import CurrentUser, DB

router = APIRouter()
UTC = timezone.utc


class GeneratePDFRequest(BaseModel):
    match_id: str
    include_sections: list[str] = ["summary", "statistics", "highlights", "heatmaps"]


@router.get("/clubs/{club_id}/reports/daily")
async def get_daily_report(club_id: str, date: str, current_user: CurrentUser, db: DB) -> dict:
    target = datetime.strptime(date, "%Y-%m-%d").replace(tzinfo=UTC)
    day_end = target + timedelta(days=1)
    matches = await db.match.find_many(
        where={"clubId": club_id, "scheduledAt": {"gte": target, "lt": day_end}},
        include={"statistics": True, "players": True},
    )
    return {
        "date": date,
        "club_id": club_id,
        "matches_count": len(matches),
        "matches": [
            {
                "id": m.id,
                "status": m.status,
                "scheduled_at": m.scheduledAt,
                "players_count": len(m.players),
            }
            for m in matches
        ],
    }


@router.get("/clubs/{club_id}/reports/weekly")
async def get_weekly_report(
    club_id: str, week_start: str, current_user: CurrentUser, db: DB
) -> dict:
    target = datetime.strptime(week_start, "%Y-%m-%d").replace(tzinfo=UTC)
    week_end = target + timedelta(days=7)
    matches = await db.match.count(
        where={"clubId": club_id, "scheduledAt": {"gte": target, "lt": week_end}}
    )
    members = await db.clubmember.count(where={"clubId": club_id})
    return {
        "week_start": week_start,
        "club_id": club_id,
        "matches_this_week": matches,
        "total_members": members,
    }


@router.get("/clubs/{club_id}/reports/monthly")
async def get_monthly_report(
    club_id: str, year: int, month: int, current_user: CurrentUser, db: DB
) -> dict:
    start = datetime(year, month, 1, tzinfo=UTC)
    end_day = calendar.monthrange(year, month)[1]
    end = datetime(year, month, end_day, 23, 59, 59, tzinfo=UTC)
    matches = await db.match.count(
        where={"clubId": club_id, "scheduledAt": {"gte": start, "lte": end}}
    )
    return {
        "year": year,
        "month": month,
        "club_id": club_id,
        "matches_this_month": matches,
    }


@router.post("/reports/generate-pdf")
async def generate_pdf_report(
    payload: GeneratePDFRequest, background_tasks: BackgroundTasks, current_user: CurrentUser, db: DB
) -> dict:
    from app.services.background_tasks import BackgroundTasksService
    background_tasks.add_task(
        BackgroundTasksService.generate_pdf_report,
        payload.match_id, current_user["id"], payload.include_sections
    )
    return {"status": "queued_locally"}


@router.get("/reports/{report_id}/download")
async def download_report(report_id: str, current_user: CurrentUser, db: DB) -> dict:
    report = await db.report.find_unique(where={"id": report_id})
    if not report:
        raise HTTPException(status_code=404, detail="Report not found")
    if not report.fileUrl:
        raise HTTPException(status_code=404, detail="Report file not yet available")
    return {"download_url": report.fileUrl, "report_id": report_id}

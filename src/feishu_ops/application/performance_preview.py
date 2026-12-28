"""Diff a performance workbook against the data already stored in the database."""

from __future__ import annotations

from datetime import date
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from feishu_ops.application.operations_ingest import parse_anchor_performance_xlsx
from feishu_ops.persistence.models import (
    AnchorPerformanceDailyModel,
    ArtifactModel,
    PerformanceDailySummaryModel,
    PiTeamModel,
)


def _number(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _same_number(left: Any, right: Any) -> bool:
    if left is None and right is None:
        return True
    if left is None or right is None:
        return False
    return float(left) == float(right)


def build_performance_preview(
    session: Session,
    team: PiTeamModel,
    artifact: ArtifactModel,
    content: bytes | None,
    canonical_rows: list[dict[str, Any]] | None,
) -> dict[str, Any]:
    detailed: list[dict[str, Any]] = []
    if content and artifact.artifact_type == "performance_xlsx":
        try:
            detailed = parse_anchor_performance_xlsx(content)
        except Exception:  # noqa: BLE001 - fall back to canonical rows
            detailed = []
    canonical: dict[date, float] = {}
    for row in canonical_rows or []:
        try:
            day = date.fromisoformat(str(row.get("report_date")))
        except (TypeError, ValueError):
            continue
        canonical[day] = float(row.get("sound_waves") or 0)
    detail_by_day = {
        record["biz_date"]: record for record in detailed if record.get("biz_date") is not None
    }
    days = sorted({*canonical.keys(), *detail_by_day.keys()})
    if artifact.business_date is not None:
        days = [day for day in days if day <= artifact.business_date]
    if not days:
        return {
            "team": team.name,
            "business_date": artifact.business_date.isoformat() if artifact.business_date else "",
            "date_range": "",
            "days_count": 0,
            "added_date_count": 0,
            "changed_date_count": 0,
            "unchanged_day_count": 0,
            "anchor_added_count": 0,
            "anchor_changed_count": 0,
            "changes": [],
        }

    existing_summaries = {
        row.biz_date: row
        for row in session.scalars(
            select(PerformanceDailySummaryModel).where(
                PerformanceDailySummaryModel.tenant_key == team.tenant_key,
                PerformanceDailySummaryModel.team_id == team.team_id,
                PerformanceDailySummaryModel.biz_date.in_(days),
            )
        ).all()
    }
    existing_anchors: dict[date, dict[str, AnchorPerformanceDailyModel]] = {}
    for row in session.scalars(
        select(AnchorPerformanceDailyModel).where(
            AnchorPerformanceDailyModel.tenant_key == team.tenant_key,
            AnchorPerformanceDailyModel.team_id == team.team_id,
            AnchorPerformanceDailyModel.biz_date.in_(days),
        )
    ).all():
        existing_anchors.setdefault(row.biz_date, {})[row.anchor_raw_name] = row

    changes: list[dict[str, Any]] = []
    added_dates: list[str] = []
    changed_dates: list[str] = []
    unchanged_days = 0
    anchor_added = 0
    anchor_changed = 0
    for day in days:
        detail = detail_by_day.get(day)
        new_total = (
            round(_number(detail.get("total_wave")) or 0)
            if detail is not None else round(canonical.get(day, 0))
        )
        existing = existing_summaries.get(day)
        if existing is None:
            added_dates.append(day.isoformat())
            changes.append({
                "kind": "date_added", "date": day.isoformat(), "total": new_total,
                "anchor_count": len(detail.get("anchors", [])) if detail else 0,
            })
        else:
            diffs: list[str] = []
            old_total = int(existing.total_wave or 0)
            if old_total != new_total:
                diffs.append(f"总音浪 {old_total:,} → {new_total:,}")
            if detail is not None:
                if not _same_number(existing.main_account_wave, detail.get("main_account_wave")):
                    old_main = _number(existing.main_account_wave)
                    new_main = _number(detail.get("main_account_wave"))
                    diffs.append(
                        f"主号音浪 {int(old_main or 0):,} → {int(new_main or 0):,}",
                    )
                if not _same_number(existing.live_hours, detail.get("live_hours")):
                    old_hours = _number(existing.live_hours)
                    new_hours = _number(detail.get("live_hours"))
                    diffs.append(
                        f"开播时长 {old_hours if old_hours is not None else '—'} → "
                        f"{new_hours if new_hours is not None else '—'}",
                    )
                old_remark = (existing.remark_raw or "").strip()
                new_remark = str(detail.get("remark_raw") or "").strip()
                if old_remark != new_remark:
                    diffs.append(f"备注 {old_remark or '空'} → {new_remark or '空'}")
            if diffs:
                changed_dates.append(day.isoformat())
                changes.append({
                    "kind": "date_changed", "date": day.isoformat(),
                    "detail": "；".join(diffs),
                })
            else:
                unchanged_days += 1

        if detail is not None:
            existing_day = existing_anchors.get(day, {})
            for raw_name, wave in detail.get("anchors", []):
                wave_int = round(_number(wave) or 0)
                old = existing_day.get(raw_name)
                if old is None:
                    anchor_added += 1
                    changes.append({
                        "kind": "anchor_added", "date": day.isoformat(),
                        "anchor": raw_name, "wave": wave_int,
                    })
                elif int(old.wave or 0) != wave_int:
                    anchor_changed += 1
                    changes.append({
                        "kind": "anchor_changed", "date": day.isoformat(),
                        "anchor": raw_name, "old": int(old.wave or 0), "new": wave_int,
                    })

    changes.sort(key=lambda item: item["date"], reverse=True)
    return {
        "team": team.name,
        "business_date": artifact.business_date.isoformat() if artifact.business_date else "",
        "date_range": f"{days[0].isoformat()} ~ {days[-1].isoformat()}",
        "days_count": len(days),
        "added_date_count": len(added_dates),
        "changed_date_count": len(changed_dates),
        "unchanged_day_count": unchanged_days,
        "anchor_added_count": anchor_added,
        "anchor_changed_count": anchor_changed,
        "changes": changes,
    }

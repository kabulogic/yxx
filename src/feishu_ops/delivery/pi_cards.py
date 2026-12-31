import html
import re
from collections import Counter
from datetime import date
from functools import lru_cache
from io import BytesIO
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont

from feishu_ops.delivery.cards import _card

UPLOAD_MENU_KEY = "upload_materials"
CONFIRM_TEAM_ACTION = "confirm_upload_team"
CONFIRM_PERFORMANCE_ACTION = "confirm_performance_import"

TREND = {"up": "上升", "down": "下降", "stable": "平稳", "insufficient_data": "数据不足"}
GUARANTEE = {
    "achieved": "已达成", "on_track": "按当前进度预计可达成",
    "at_risk": "按当前进度存在缺口", "target_missing": "音浪目标未配置",
}
ACTIONS = {
    "review_schedule": "复盘高产时段和出场安排，优先保留表现稳定的场次。",
    "review_guarantee": "核对本月剩余排班与团队目标，安排后续追赶计划。",
    "confirm_target": "补充同口径的月度音浪保底目标。",
    "review_opening": "对照流量较好的场次，复盘开场内容与进房承接。",
    "test_slot": "选择同类场次做时段对照，记录后续流量变化。",
    "complete_history": "补齐过去三天的同口径素材后，再复核趋势或复送情况。",
    "follow_fans": "优先关注互动较强的粉丝，安排下场回访。",
}


def safe_label(value: object) -> str:
    text = " ".join(str(value).split()).replace(chr(96), "")
    return re.sub(r"([\\*_~|\[\]])", r"\\\1", html.escape(text))[:160]


def team_upload_form(
    operator_id: str, lines: list[str] | None = None, title: str = "上传素材",
) -> dict[str, Any]:
    card = _card(title, lines or ["**团名**"])
    card["body"]["elements"].append({
        "tag": "form",
        "name": "upload_team",
        "elements": [
            {
                "tag": "input",
                "name": "team_name",
                "required": True,
                "placeholder": {"tag": "plain_text", "content": "输入团队名称"},
                "width": "fill",
                "max_length": 128,
            },
            {
                "tag": "button",
                "name": "confirm_team",
                "text": {"tag": "plain_text", "content": "确认团队"},
                "type": "primary",
                "action_type": "form_submit",
                "value": {"action": CONFIRM_TEAM_ACTION, "owner_open_id": operator_id},
            },
        ],
    })
    return card


def team_upload_card(team: str, upload_groups: tuple[str, ...]) -> dict[str, Any]:
    lines = [f"当前团队 **{safe_label(team)}**"]
    if not upload_groups:
        lines.append("当前账号还没有这个团队的素材上传权限，请联系管理员。")
        return _card("团队已确认", lines)
    lines.append("请在本会话的输入框用「＋」添加附件，或在桌面端直接把文件拖入会话发送。")
    guides = {
        "performance": "**业绩表 · CSV 或 XLSX**\n发送包含业务日期和音浪明细的原表。",
        "sessions": "**当日场次列表 · CSV**\n发送包含开播时间和进房人数的导出表。",
        "screenshots": (
            "**单场截图 · PNG、JPG 或 WebP**\n"
            "需要流量明细、首次送礼和点赞打赏三类截图。单张发送时先发流量明细，"
            "等归档确认后再发粉丝截图。也可把同场截图打包成一个 ZIP，最大 32 MB。"
        ),
    }
    lines.extend(guides[group] for group in upload_groups)
    lines.append("可以分次提交。收到素材后，机器人会自动识别并回复接收结果。")
    return _card("团队已确认 · 上传素材", lines)


def actions_for(skill: str, result: dict[str, Any]) -> list[str]:
    if skill == "performance-trend":
        status = result["guarantee_status"]
        extra = {"at_risk": "review_guarantee", "target_missing": "confirm_target"}.get(status)
        return ["review_schedule", extra] if extra else ["review_schedule"]
    if skill == "return-gift-potential-fans":
        return ["follow_fans"] if result["return_gift_rate"] is not None else [
            "complete_history", "follow_fans",
        ]
    if skill == "session_traffic_funnel":
        return ["review_opening", "test_slot"] if result.get("history_days_available") else [
            "complete_history", "review_opening",
        ]
    if skill == "session_fan_retention_ops":
        return ["follow_fans"] if result.get("return_gift_rate") is not None else [
            "complete_history", "follow_fans",
        ]
    if skill == "anchor_support_guard":
        actions = ["review_schedule"]
        if result.get("pending_approvals"):
            actions.append("review_guarantee")
        if result.get("reviews"):
            actions.append("follow_fans")
        return actions
    return ["review_opening", "test_slot"] if result["history_days"] else ["complete_history"]


def business_card(
    skill: str, team: str, day: str, result: dict[str, Any], actions: list[str],
) -> dict[str, Any]:
    lines = [f"**{safe_label(team)}** · {day}"]
    template = "blue"
    if skill == "performance-trend":
        title = "月度业绩研判"
        lines += [
            f"当日合计 **{result['daily_sound_waves']:,}** 音浪",
            (
                f"月度累计 **{result['monthly_cumulative_sound_waves']:,}** 音浪"
                f"　｜　业绩走势 **{TREND[result['trend_status']]}**"
            ),
            f"保底进度 · {GUARANTEE[result['guarantee_status']]}",
        ]
        risks = {
            "daily_trend_declining": "日业绩走低", "guarantee_gap": "月度保底进度存在缺口",
            "insufficient_data": "月度明细不足",
        }
        if result["risk_points"]:
            lines.append("风险 · " + "、".join(risks[key] for key in result["risk_points"]))
            template = "orange"
    elif skill == "session-traffic-trend":
        title = "场次流量趋势"
        metric = "曝光" if result.get("traffic_metric") == "exposure" else "进房"
        lines += [
            f"当日场次{metric}人数 **{result['current_total_traffic']:,}**",
            f"走势 **{TREND[result['trend_status']]}**　｜　近三天覆盖 **{result['history_days']} 天**",
        ]
        if result["history_days"]:
            lines.append(f"历史日均流量 **{result['historical_average_traffic']:,}**")
        for item in result["focus_sessions"][:3]:
            lines.append(f"- 优先复盘 {safe_label(item['session_id'])} · 流量 {item['current_traffic']:,}")
    elif skill == "session_traffic_funnel":
        title = "单日场次流量诊断"
        metrics = result.get("metrics", {})
        def rate_text(key: str) -> str:
            item = metrics.get(key, {})
            value = item.get("value")
            text = f"{value:.1%}" if isinstance(value, (int, float)) else "—"
            return f"{text}（{TREND.get(item.get('trend', 'stable'), item.get('trend', ''))}）"
        pool = result.get("traffic_pool", {})
        lines += [
            f"有效场次 **{result.get('valid_session_count', 0)}**　｜　剔除 **{result.get('excluded_session_count', 0)}**",
            f"进房率 {rate_text('enter_rate')}　｜　送礼率 {rate_text('gift_rate')}　｜　评论率 {rate_text('comment_rate')}",
            f"流量池 · **{pool.get('tier_label', '—')}**"
            + (
                f"（单小时曝光 **{pool['hourly_exposure']:,.0f}**）"
                if isinstance(pool.get("hourly_exposure"), (int, float)) else ""
            ),
            f"优化重心 · {pool.get('focus', '')}",
        ]
        for line in result.get("suggestions", [])[:3]:
            lines.append(f"- {safe_label(line)}")
    elif skill == "session_fan_retention_ops":
        title = "单场粉丝留存复盘"
        rate = result.get("return_gift_rate")
        rate_text = f"**{rate:.1%}**" if isinstance(rate, (int, float)) else "待补足前 3 天首礼基线"
        lines += [
            f"返场复送率 · {rate_text}　｜　首礼基线 **{result.get('first_gift_baseline_count', 0)}** 人",
        ]
        diagnosis = result.get("duration_diagnosis", {})
        if diagnosis.get("range") == "45-75":
            lines.append(
                f"时长 **{diagnosis.get('duration_minutes')} 分钟** · 流量池 "
                f"**{diagnosis.get('tier_label', '—')}**"
            )
        elif diagnosis.get("range") == "long":
            hourly = diagnosis.get("hourly_wave")
            lines.append(
                f"长场次 **{diagnosis.get('duration_minutes')} 分钟** · 每小时音浪 "
                f"**{hourly:,.0f}**" if isinstance(hourly, (int, float)) else "长场次时长已记录"
            )
        fans = result.get("potential_fans", [])[:6]
        if fans:
            lines.append("**可优先跟进**\n" + "\n".join(
                f"- {safe_label(item['name'])} · {safe_label(item.get('reason', ''))} · 本场 {item.get('current_wave', 0):,}"
                for item in fans
            ))
        whales = result.get("whale_trends", [])[:3]
        if whales:
            lines.append("**大额用户趋势**\n" + "\n".join(
                f"- {safe_label(item['name'])} · {safe_label(item['trend'])}"
                for item in whales
            ))
    elif skill == "anchor_support_guard":
        title = "主播扶持与淘汰研判"
        cycles = result.get("cycles", [])
        lines.append(f"覆盖主播周期 **{len(cycles)}** 个")
        for item in result.get("pending_approvals", [])[:4]:
            lines.append(
                f"- 待审批 {safe_label(item.get('anchor_name'))} · 周期 {item.get('cycle_no')}"
                f" · {safe_label(item.get('tier_label'))} · {item.get('support_amount', 0):,.0f} 元"
            )
        for item in result.get("reviews", [])[:4]:
            label = "淘汰提示" if item.get("result") == "elimination_hint" else "通过/正常"
            lines.append(
                f"- 第 {item.get('window_day')} 天研判 {safe_label(item.get('anchor_name'))} · {label}"
            )
        missing = result.get("missing_first_live", [])
        if missing:
            lines.append(f"待补齐首播日期 **{len(missing)}** 位主播")
        if not cycles and not result.get("reviews"):
            lines.append("当前日期没有命中 30/45/60 天窗口。")
    else:
        title = "返场复送与潜力粉丝"
        rate = result["return_gift_rate"]
        rate_text = f"**{rate:.1%}**" if rate is not None else "待补足同场粉丝身份、打赏或历史证据"
        lines += [
            f"返场复送率 · {rate_text}",
            f"单场流量 **{result['session_traffic']:,}**　｜　近三天覆盖 **{result['history_days']} 天**",
        ]
        fans = result["potential_fans"][:8]
        levels = {"high": "高", "medium": "中", "low": "低"}
        if fans:
            lines.append("**可优先跟进**\n" + "\n".join(
                f"- {safe_label(item['name'])} · 潜力{levels[item['potential_level']]}"
                for item in fans
            ))
    lines.extend(f"- {ACTIONS[key]}" for key in actions)
    card = _card(title, lines)
    card["header"]["template"] = template
    return card


_CELEBRATION_ASSETS = Path(__file__).resolve().parent / "assets"
_CELEBRATION_BG = _CELEBRATION_ASSETS / "celebration_bg.jpg"
_CELEBRATION_TROPHY = _CELEBRATION_ASSETS / "celebration_trophy.png"
_CELEBRATION_FONT = _CELEBRATION_ASSETS / "celebration_font.ttf"


@lru_cache(maxsize=1)
def _celebration_background() -> Image.Image:
    return Image.open(_CELEBRATION_BG).convert("RGB").resize((1080, 1920), Image.LANCZOS)


@lru_cache(maxsize=1)
def _celebration_trophy_circle() -> tuple[Image.Image, Image.Image, tuple[int, int, int, int]]:
    source = Image.open(_CELEBRATION_TROPHY).convert("RGB").resize((1080, 1920), Image.LANCZOS)
    radius = 250
    box = (540 - radius, 300 - radius, 540 + radius, 300 + radius)
    circle = source.crop(box)
    mask = Image.new("L", circle.size, 0)
    ImageDraw.Draw(mask).ellipse((4, 4, circle.size[0] - 4, circle.size[1] - 4), fill=255)
    return circle, mask, box


def _celebration_runs(text: str) -> list[tuple[bool, str]]:
    runs: list[tuple[bool, str]] = []
    for char in text:
        latin = ord(char) < 128
        if runs and runs[-1][0] == latin:
            runs[-1] = (latin, runs[-1][1] + char)
        else:
            runs.append((latin, char))
    return runs


def _celebration_fonts(size: int) -> tuple[ImageFont.FreeTypeFont, ImageFont.FreeTypeFont]:
    return (
        ImageFont.truetype(str(_CELEBRATION_FONT), size),
        ImageFont.load_default(size=size),
    )


def _celebration_width(text: str, size: int) -> float:
    cjk_font, latin_font = _celebration_fonts(size)
    return sum(
        (latin_font if latin else cjk_font).getlength(chunk)
        for latin, chunk in _celebration_runs(text)
    )


def _celebration_fit(text: str, base: int, max_width: int) -> int:
    size = base
    while size > 24 and _celebration_width(text, size) > max_width:
        size -= 2
    return size


def _draw_celebration_text(
    draw: ImageDraw.ImageDraw, center_x: int, center_y: int, text: str, size: int,
    fill: str, stroke: str, stroke_width: int,
) -> None:
    cjk_font, latin_font = _celebration_fonts(size)
    width = _celebration_width(text, size)
    x = center_x - width / 2
    for latin, chunk in _celebration_runs(text):
        font = latin_font if latin else cjk_font
        draw.text(
            (x, center_y), chunk, font=font, fill=fill, anchor="lm",
            stroke_width=stroke_width, stroke_fill=stroke,
        )
        x += font.getlength(chunk)


def batch_upload_receipt_card(total: int, receipts: list[dict[str, Any]]) -> dict[str, Any]:
    """One summary receipt for a multi-image post instead of one card per image."""
    lines = [f"**本次共收到 {total} 个附件**"]
    labels: Counter[str] = Counter()
    missing = unknown = failed = archived = preview = 0
    for receipt in receipts:
        message = str(receipt.get("message") or "")
        match = re.search(r"素材类型 \*\*(.+?)\*\*", message)
        label = match.group(1) if match else "未识别"
        labels[label] += 1
        if "请先上传能看清开播时间的同场流量明细" in message:
            missing += 1
        elif "请确认素材类型" in message or "待确认" in message:
            unknown += 1
        elif "已读取业绩表" in message:
            preview += 1
        elif (
            "识别失败" in message or "附件读取失败" in message
            or "无法确认发送者身份" in message or "未授权" in message
            or "附件已保存，请联系管理员" in message or "处理失败" in message
        ):
            failed += 1
        elif (
            "已归档业务数据" in message or "已复用" in message
            or "已处理过" in message or "已保存" in message
        ):
            archived += 1
    if labels:
        lines.append("**素材类型：**")
        for label, count in labels.most_common():
            lines.append(f"- {label}：**{count}** 个")
    if archived:
        lines.append(f"已归档 **{archived}** 个")
    if preview:
        lines.append(f"待确认保存 **{preview}** 个")
    if missing:
        lines.append(f"缺少同场流量明细 **{missing}** 个")
    if unknown:
        lines.append(f"待确认类型 **{unknown}** 个")
    if failed:
        lines.append(f"处理失败 **{failed}** 个")
    accounted = archived + preview + missing + unknown + failed
    if total > accounted:
        lines.append(f"其他/未返回结果 **{total - accounted}** 个")
    if missing:
        lines.append(
            "请先上传一张能看清开播时间的场次流量详情图，再重新发送这批粉丝截图。"
        )
    if unknown:
        lines.append("部分图片无法确认素材类型，请检查截图是否清晰，或单独重新上传。")
    if failed:
        lines.append("部分图片处理失败，请稍后单独重新上传。")
    if not receipts:
        lines.append("没有新的处理结果，这些图片可能之前已经处理过。")
    elif archived == total and not (missing or unknown or failed or preview):
        lines.append("已全部归档。")
    return _card("本次上传结果", lines)


def celebration_copy(day: str, waves: float, team_name: str) -> tuple[str, str]:
    """Build the Feishu post title/body for a celebration message.

    Sound waves are converted at 10 waves = 1 CNY, then floored to whole 万.
    Examples: 620,000 waves -> 6万; 1,140,000 waves -> 11万.
    """
    try:
        parsed = date.fromisoformat(day)
        title = f"{parsed.year}年{parsed.month}月{parsed.day}日喜报"
    except ValueError:
        title = f"{day}喜报"
    wan = int(float(waves) // 100_000)
    team = " ".join(str(team_name or "").split()) or "团队"
    return title, f"恭喜{team}单日突破{wan}万🎉🎉🎉"


def celebration_png(
    day: str, waves: float, team_name: str = "", threshold: int = 300_000,
) -> bytes:
    image = _celebration_background().copy()
    circle, mask, box = _celebration_trophy_circle()
    image.paste(circle, (box[0], box[1]), mask)
    draw = ImageDraw.Draw(image)
    radius = 250
    draw.ellipse((540 - radius, 300 - radius, 540 + radius, 300 + radius), outline="#F3D27A", width=10)
    draw.ellipse((540 - radius + 14, 300 - radius + 14, 540 + radius - 14, 300 + radius - 14), outline="#C8963E", width=3)

    _draw_celebration_text(draw, 540, 760, "喜  报", 190, "#FFE9A8", "#9E5A12", 6)
    _draw_celebration_text(draw, 540, 900, "热 烈 祝 贺", 64, "#FFF1C9", "#7A3B08", 2)
    if team_name:
        size = _celebration_fit(team_name, 120, 940)
        _draw_celebration_text(draw, 540, 1040, team_name, size, "#FFFFFF", "#8C3A18", 5)
    _draw_celebration_text(draw, 540, 1175, f"{day} 单日总音浪", 52, "#FFE9A8", "#6B2B08", 2)
    waves_text = f"{waves:,.0f}"
    size = _celebration_fit(waves_text, 176, 940)
    _draw_celebration_text(draw, 540, 1340, waves_text, size, "#FFE9A8", "#9E5A12", 5)
    output = BytesIO()
    image.save(output, format="PNG", optimize=True)
    return output.getvalue()


def _button(label: str, action: str, value: dict[str, Any], kind: str) -> dict[str, Any]:
    return {
        "tag": "button",
        "text": {"tag": "plain_text", "content": label},
        "type": kind,
        "behaviors": [{"type": "callback", "value": {**value, "action": action}}],
    }


def performance_preview_card(
    team: str, day: str, preview: dict[str, Any], artifact_id: str,
    team_id: str, owner_open_id: str,
) -> dict[str, Any]:
    lines = [f"**{safe_label(team)}** · 业务日期 **{day}**"]
    if preview.get("date_range"):
        lines.append(
            f"有效数据范围：{preview['date_range']}（{preview.get('days_count', 0)} 天）"
        )
    lines.append(
        f"本次将更新：新增日期 **{preview.get('added_date_count', 0)}** 天 · "
        f"修改日期 **{preview.get('changed_date_count', 0)}** 天 · "
        f"新增主播业绩 **{preview.get('anchor_added_count', 0)}** 条 · "
        f"修改主播业绩 **{preview.get('anchor_changed_count', 0)}** 条"
    )
    if preview.get("unchanged_day_count"):
        lines.append(f"未变化：{preview['unchanged_day_count']} 天")
    changes = preview.get("changes") or []
    if changes:
        lines.append("**更新明细：**")
        for change in changes[:12]:
            kind = change.get("kind")
            if kind == "date_added":
                suffix = (
                    f" · 主播 {change.get('anchor_count', 0)} 人"
                    if change.get("anchor_count") else ""
                )
                lines.append(
                    f"- 新增 {change['date']}：总音浪 {change.get('total', 0):,}{suffix}"
                )
            elif kind == "date_changed":
                lines.append(f"- 更新 {change['date']}：{change.get('detail', '')}")
            elif kind == "anchor_added":
                lines.append(
                    f"- 新增 {change['date']} · {safe_label(change.get('anchor'))}："
                    f"{change.get('wave', 0):,} 音浪"
                )
            elif kind == "anchor_changed":
                lines.append(
                    f"- 更新 {change['date']} · {safe_label(change.get('anchor'))}："
                    f"{change.get('old', 0):,} → {change.get('new', 0):,} 音浪"
                )
        if len(changes) > 12:
            lines.append(f"- 另有 {len(changes) - 12} 条更新")
    else:
        lines.append("与数据库已入库数据一致，没有需要修改的数据。")
    lines.append("请核对以上内容，确认无误后点击下方「确认并保存」。保存后会更新业绩数据，并自动生成最新的业绩分析和喜报。")
    card = _card("业绩表更新确认", lines)
    card["header"]["template"] = "orange"
    card["body"]["elements"].append(_button(
        "确认并保存", CONFIRM_PERFORMANCE_ACTION,
        {
            "artifact_id": artifact_id,
            "team_id": team_id,
            "owner_open_id": owner_open_id,
        },
        "primary",
    ))
    return card


def anchor_approval_card(
    result: dict[str, Any], team_name: str, day: str,
) -> dict[str, Any]:
    pending = result.get("pending_approvals", [])
    lines = [
        f"**{safe_label(team_name)}** · {day}",
        "以下扶持周期需要总监审批（超额审批档 / 特批档）：",
    ]
    for item in pending[:10]:
        lines.append(
            f"- {safe_label(item.get('anchor_name'))} · 第 {item.get('cycle_no')} 周期 · "
            f"{safe_label(item.get('tier_label'))} · {item.get('support_amount', 0):,.0f} 元 · "
            f"音浪 {item.get('wave_total', 0):,}"
        )
    card = _card("扶持档位审批", lines)
    card["header"]["template"] = "orange"
    value_base = {
        "tenant_key": result.get("tenant_key"),
        "team_id": result.get("team_id"),
        "required_role": "director",
    }
    for item in pending[:5]:
        value = {
            **value_base,
            "anchor_id": item.get("anchor_id"),
            "cycle_no": item.get("cycle_no"),
        }
        card["body"]["elements"].extend([
            _button("通过", "approve_support", value, "primary"),
            _button("驳回", "reject_support", value, "danger"),
        ])
    return card

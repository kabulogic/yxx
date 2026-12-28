from types import SimpleNamespace

from feishu_ops.admin.service import _visible_anchor_links


def link(team_id: str, status: str, *, active: bool, joined: int = 1, left: int | None = None):
    return SimpleNamespace(
        team_id=team_id, status=status, is_active=active,
        joined_at=joined, left_at=left,
    )


def test_visible_anchor_links_uses_current_team_after_transfer() -> None:
    links = [
        link("old", "transferred", active=False, joined=1, left=2),
        link("new", "active", active=True, joined=2),
    ]
    assert [item.team_id for item in _visible_anchor_links(links)] == ["new"]


def test_visible_anchor_links_keeps_suspended_and_terminated_last_team() -> None:
    assert [item.team_id for item in _visible_anchor_links([
        link("old", "transferred", active=False, joined=1, left=2),
        link("current", "suspended", active=False, joined=2, left=3),
    ])] == ["current"]
    assert [item.team_id for item in _visible_anchor_links([
        link("older", "terminated", active=False, joined=1, left=2),
        link("last", "terminated", active=False, joined=2, left=5),
    ])] == ["last"]
    assert _visible_anchor_links([]) == []

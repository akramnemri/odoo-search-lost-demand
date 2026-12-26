"""`shop eval dashboards` (Task 8.0f): the rounds, the medians and the table, without a browser."""

from __future__ import annotations

from shoptools.eval import dashboards
from shoptools.eval.dashboards import Board, Row

META = {
    "command": "uv run shop eval dashboards",
    "git": "0123456789abcdef",
    "run_id": "dashboards-20270102T110000Z",
    "from": "now-30d",
    "to": "now",
    "events": 10_297_789,
    "loads": 3,
    "kibana_memory_mb": 2048,
    "machine": {"os": "Windows 11"},
}


def test_every_dashboard_is_listed_with_the_panels_that_draw_data() -> None:
    found = dashboards.boards()
    assert [board.number for board in found] == list(range(8))
    assert len({board.id for board in found}) == 8
    assert all(board.panels > 0 for board in found)
    volume = found[7]
    assert volume.panels == 3  # four panels, one is the tab bar


def test_dashboards_are_loaded_in_rounds_after_one_load_that_is_not_counted() -> None:
    a, b = Board(0, "a", "A", 1), Board(1, "b", "B", 1)
    calls: list[tuple[int, int]] = []
    times = iter([99.0, 1.0, 5.0, 2.0, 6.0, 9.0, 4.0])
    without_data: list[tuple[int, int]] = []

    def load(board: Board, number: int, no_data: bool) -> float:
        if no_data:
            without_data.append((board.number, number))
            return 0.5
        calls.append((board.number, number))
        return next(times)

    rows = dashboards.measure([a, b], 3, load, lambda text: None)

    assert calls == [(0, 0), (0, 1), (1, 3), (0, 5), (1, 7), (0, 9), (1, 11)]
    assert without_data == [(0, 2), (1, 4), (0, 6), (1, 8), (0, 10), (1, 12)]
    empty = (0.5, 0.5, 0.5)
    assert rows == [Row(0, "A", (1.0, 2.0, 9.0), empty), Row(1, "B", (5.0, 6.0, 4.0), empty)]
    assert [row.median for row in rows] == [2.0, 5.0]
    assert [row.met for row in rows] == [True, False]  # exactly 5 s is not under 5 s


def test_each_load_has_its_own_address_so_the_browser_really_loads_the_page() -> None:
    board = Board(7, "shop-dashboard-7-volume", "7 · Volume", 3)
    first, second = (dashboards.board_url(board, "now-30d", "now", number) for number in (1, 2))
    assert first.split("#")[0] != second.split("#")[0]
    assert "#/view/shop-dashboard-7-volume?_g=" in first


def test_the_table_says_which_dashboards_miss_the_target() -> None:
    text = dashboards.render(
        [
            Row(5, "5 · Demand", (4.0, 4.5, 6.0), (3.9, 4.1, 4.0)),
            Row(6, "6 · Search", (7.0, 7.5, 6.0), (5.0, 5.0, 5.0)),
        ],
        META,
    )
    assert "| 5 · Demand | named | 4.00, 4.50, 6.00 | 4.50 | yes | 4.00 |" in text
    assert "| 6 · Search | extra row | 7.00, 7.50, 6.00 | 7.00 | **no** | 5.00 |" in text
    assert "git 0123456" in text and "10,297,789 events" in text

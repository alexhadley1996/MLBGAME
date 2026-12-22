from webapp import printsheet


def _overlaps(a: printsheet.Slot, b: printsheet.Slot) -> bool:
    eps = 1e-6
    return not (
        a.x + a.width <= b.x + eps
        or b.x + b.width <= a.x + eps
        or a.y + a.height <= b.y + eps
        or b.y + b.height <= a.y + eps
    )


def _assert_layout_valid(lo: printsheet.SheetLayout):
    for s in lo.slots:
        assert s.x >= 0.25 - 1e-6
        assert s.y >= 0.25 - 1e-6
        assert s.x + s.width <= lo.page_width - 0.25 + 1e-6
        assert s.y + s.height <= lo.page_height - 0.25 + 1e-6
        dims = tuple(sorted((s.width, s.height)))
        assert dims == (printsheet.CARD_WIDTH_IN, printsheet.CARD_HEIGHT_IN)
    for i, a in enumerate(lo.slots):
        for b in lo.slots[i + 1:]:
            assert not _overlaps(a, b), f"Slots {a.index} and {b.index} overlap"


def test_letter9_geometry():
    lo = printsheet.get_layout("letter9")
    assert lo.page_width == 8.5 and lo.page_height == 11.0
    assert lo.capacity == 9
    assert all(not s.rotated and s.angle == 0 for s in lo.slots)
    _assert_layout_valid(lo)
    # Top-left and bottom-right corners of the 3x3 grid
    assert (lo.slots[0].x, lo.slots[0].y) == (0.5, 0.25)
    assert (lo.slots[8].x, lo.slots[8].y) == (5.5, 7.25)


def test_tabloid19_geometry():
    lo = printsheet.get_layout("tabloid19")
    assert lo.page_width == 11.0 and lo.page_height == 17.0
    assert lo.capacity == 19
    portrait = [s for s in lo.slots if not s.rotated]
    rotated = [s for s in lo.slots if s.rotated]
    assert len(portrait) == 16
    assert len(rotated) == 3
    assert all(s.width == 2.5 and s.height == 3.5 and s.angle == 0 for s in portrait)
    assert all(s.width == 3.5 and s.height == 2.5 and s.angle == -90 for s in rotated)
    _assert_layout_valid(lo)
    # Middle strip sits cleanly between top 2 rows (y=0.25..7.25) and bottom 2 rows (y=9.75..16.75)
    assert [s.x for s in rotated] == [0.25, 3.75, 7.25]
    assert all(s.y == 7.25 for s in rotated)


def test_duplex_horizontal_mirroring():
    for key in ("letter9", "tabloid19"):
        lo = printsheet.get_layout(key)
        mirrored = [printsheet.mirror_slot(s, lo.page_width) for s in lo.slots]
        for front, back in zip(lo.slots, mirrored):
            assert abs(back.x - (lo.page_width - front.x - front.width)) < 1e-6
            assert abs(back.y - front.y) < 1e-6
            assert back.width == front.width and back.height == front.height
            assert back.rotated == front.rotated
            if front.rotated:
                assert front.angle == -90 and back.angle == 90
            else:
                assert front.angle == 0 and back.angle == 0
            # Mirroring twice is identity
            assert printsheet.mirror_slot(back, lo.page_width) == front
        # Mirrored slots are also non-overlapping and in bounds
        for i, a in enumerate(mirrored):
            assert 0.25 - 1e-6 <= a.x and a.x + a.width <= lo.page_width - 0.25 + 1e-6
            for b in mirrored[i + 1:]:
                assert not _overlaps(a, b)


def test_pagination_and_partial_backs():
    assert printsheet.paginate([], "letter9") == []

    # 10 cards on 9-up Letter -> 2 sheets (4 pages with backs, 2 without)
    pages_duplex = printsheet.paginate(list(range(10)), "letter9", include_backs=True)
    assert [(p.sheet_number, p.side, len(p.placed)) for p in pages_duplex] == [
        (1, "front", 9), (1, "back", 9), (2, "front", 1), (2, "back", 1),
    ]
    # Sheet 2 has 1 card at top-left (0.5, 0.25); mirrored back must be top-right (5.5, 0.25)
    assert (pages_duplex[2].placed[0].slot.x, pages_duplex[2].placed[0].slot.y) == (0.5, 0.25)
    assert (pages_duplex[3].placed[0].slot.x, pages_duplex[3].placed[0].slot.y) == (5.5, 0.25)

    pages_single = printsheet.paginate(list(range(10)), "letter9", include_backs=False)
    assert [(p.sheet_number, p.side, len(p.placed)) for p in pages_single] == [
        (1, "front", 9), (2, "front", 1),
    ]

    # 20 cards on 19-up Tabloid -> 2 sheets (4 pages with backs)
    tab_pages = printsheet.paginate(list(range(20)), "tabloid19", include_backs=True)
    assert [(p.sheet_number, p.side, len(p.placed)) for p in tab_pages] == [
        (1, "front", 19), (1, "back", 19), (2, "front", 1), (2, "back", 1),
    ]
    # Sheet 2 single card on 11" Tabloid: front (0.5, 0.25) -> back (8.0, 0.25)
    assert (tab_pages[2].placed[0].slot.x, tab_pages[2].placed[0].slot.y) == (0.5, 0.25)
    assert (tab_pages[3].placed[0].slot.x, tab_pages[3].placed[0].slot.y) == (8.0, 0.25)

    # Rotated middle slots on Tabloid (indices 8, 9, 10) mirror left-to-right and flip angle
    front_rot = [p.slot for p in tab_pages[0].placed[8:11]]
    back_rot = [p.slot for p in tab_pages[1].placed[8:11]]
    assert [s.x for s in front_rot] == [0.25, 3.75, 7.25]
    assert [s.x for s in back_rot] == [7.25, 3.75, 0.25]
    assert [s.angle for s in front_rot] == [-90, -90, -90]
    assert [s.angle for s in back_rot] == [90, 90, 90]


def test_cut_marks_stay_in_margins():
    for key in ("letter9", "tabloid19"):
        lo = printsheet.get_layout(key)
        pages = printsheet.paginate(list(range(lo.capacity)), key, include_backs=False, include_cut_marks=True)
        marks = pages[0].cut_marks
        assert len(marks) > 0
        for m in marks:
            assert 0 <= m.x1 <= lo.page_width and 0 <= m.x2 <= lo.page_width
            assert 0 <= m.y1 <= lo.page_height and 0 <= m.y2 <= lo.page_height
            # Each tick stays strictly outside every card interior
            for s in lo.slots:
                in_x = min(m.x1, m.x2) > s.x and max(m.x1, m.x2) < s.x + s.width
                in_y = min(m.y1, m.y2) > s.y and max(m.y1, m.y2) < s.y + s.height
                assert not (in_x and in_y)

        no_marks = printsheet.paginate(list(range(3)), key, include_backs=False, include_cut_marks=False)
        assert no_marks[0].cut_marks == ()



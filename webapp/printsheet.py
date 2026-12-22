"""Print sheet geometry, duplex mirroring, and pagination for Diamond Dice cards.

Two standard US print-and-cut layouts for 2.5" x 3.5" baseball cards:
- letter9:   9-up on US Letter (8.5" x 11") — 3x3 portrait grid.
- tabloid19: 19-up on US Tabloid (11" x 17") — 8 portrait (top 2x4) +
             3 rotated 90 deg (middle strip) + 8 portrait (bottom 2x4).

Back pages mirror every slot horizontally across the vertical page centerline
for standard long-edge duplex printing, reversing the 90 deg rotation on the
rotated slots so front and back orient 1:1 when cut.
"""
from dataclasses import dataclass
from typing import Any, Sequence

CARD_WIDTH_IN = 2.5
CARD_HEIGHT_IN = 3.5
DEFAULT_LAYOUT = "letter9"


@dataclass(frozen=True)
class Slot:
    index: int
    x: float
    y: float
    width: float
    height: float
    rotated: bool = False
    angle: int = 0  # 0 for portrait, -90 for rotated front, +90 for rotated back


@dataclass(frozen=True)
class CutMark:
    x1: float
    y1: float
    x2: float
    y2: float


@dataclass(frozen=True)
class SheetLayout:
    key: str
    label: str
    paper_name: str
    page_width: float
    page_height: float
    slots: tuple[Slot, ...]

    @property
    def capacity(self) -> int:
        return len(self.slots)

    @property
    def css_size(self) -> str:
        return f"{self.page_width:g}in {self.page_height:g}in"


@dataclass(frozen=True)
class PlacedSlot:
    slot: Slot
    item: Any


@dataclass(frozen=True)
class PrintPage:
    sheet_number: int
    side: str  # "front" or "back"
    layout: SheetLayout
    placed: tuple[PlacedSlot, ...]
    cut_marks: tuple[CutMark, ...]


def build_letter9_layout() -> SheetLayout:
    """9-up US Letter (8.5" x 11"): 3x3 portrait grid, 0.5" L/R and 0.25" T/B margins."""
    page_w, page_h = 8.5, 11.0
    margin_x = round((page_w - 3 * CARD_WIDTH_IN) / 2, 6)   # 0.5"
    margin_y = round((page_h - 3 * CARD_HEIGHT_IN) / 2, 6)  # 0.25"
    slots = []
    idx = 0
    for row in range(3):
        for col in range(3):
            slots.append(Slot(
                index=idx,
                x=round(margin_x + col * CARD_WIDTH_IN, 6),
                y=round(margin_y + row * CARD_HEIGHT_IN, 6),
                width=CARD_WIDTH_IN,
                height=CARD_HEIGHT_IN,
                rotated=False,
                angle=0,
            ))
            idx += 1
    return SheetLayout(
        key="letter9",
        label='9-up Letter (8.5" × 11")',
        paper_name='US Letter (8.5" × 11")',
        page_width=page_w,
        page_height=page_h,
        slots=tuple(slots),
    )


def build_tabloid19_layout() -> SheetLayout:
    """19-up US Tabloid (11" x 17"): 8 portrait + 3 rotated middle + 8 portrait.

    Vertical: 0.25" margin + 7.0" (2 portrait rows) + 2.5" (1 rotated row)
              + 7.0" (2 portrait rows) + 0.25" margin = 17.0".
    Horizontal: portrait rows 4 x 2.5" = 10.0" (0.5" L/R margins);
                rotated row   3 x 3.5" = 10.5" (0.25" L/R margins).
    """
    page_w, page_h = 11.0, 17.0
    margin_y = 0.25
    portrait_x0 = round((page_w - 4 * CARD_WIDTH_IN) / 2, 6)    # 0.5"
    rotated_x0 = round((page_w - 3 * CARD_HEIGHT_IN) / 2, 6)    # 0.25"
    slots = []
    idx = 0

    # Top 2 portrait rows (8 cards)
    for row in range(2):
        for col in range(4):
            slots.append(Slot(
                index=idx,
                x=round(portrait_x0 + col * CARD_WIDTH_IN, 6),
                y=round(margin_y + row * CARD_HEIGHT_IN, 6),
                width=CARD_WIDTH_IN,
                height=CARD_HEIGHT_IN,
                rotated=False,
                angle=0,
            ))
            idx += 1

    # Middle rotated row (3 cards, CCW -90 deg so card top points left)
    mid_y = round(margin_y + 2 * CARD_HEIGHT_IN, 6)  # 7.25"
    for col in range(3):
        slots.append(Slot(
            index=idx,
            x=round(rotated_x0 + col * CARD_HEIGHT_IN, 6),
            y=mid_y,
            width=CARD_HEIGHT_IN,
            height=CARD_WIDTH_IN,
            rotated=True,
            angle=-90,
        ))
        idx += 1

    # Bottom 2 portrait rows (8 cards)
    bot_y0 = round(mid_y + CARD_WIDTH_IN, 6)  # 9.75"
    for row in range(2):
        for col in range(4):
            slots.append(Slot(
                index=idx,
                x=round(portrait_x0 + col * CARD_WIDTH_IN, 6),
                y=round(bot_y0 + row * CARD_HEIGHT_IN, 6),
                width=CARD_WIDTH_IN,
                height=CARD_HEIGHT_IN,
                rotated=False,
                angle=0,
            ))
            idx += 1

    return SheetLayout(
        key="tabloid19",
        label='19-up Tabloid (11" × 17")',
        paper_name='US Tabloid (11" × 17")',
        page_width=page_w,
        page_height=page_h,
        slots=tuple(slots),
    )


LAYOUTS: dict[str, SheetLayout] = {
    "letter9": build_letter9_layout(),
    "tabloid19": build_tabloid19_layout(),
}


def get_layout(key: str | None) -> SheetLayout:
    return LAYOUTS.get((key or "").strip().lower(), LAYOUTS[DEFAULT_LAYOUT])


def mirror_slot(slot: Slot, page_width: float) -> Slot:
    """Horizontally mirror a slot for long-edge duplex printing."""
    return Slot(
        index=slot.index,
        x=round(page_width - slot.x - slot.width, 6),
        y=round(slot.y, 6),
        width=slot.width,
        height=slot.height,
        rotated=slot.rotated,
        angle=(-slot.angle if slot.rotated else 0),
    )


def cut_marks_for_slots(slots: Sequence[Slot], page_width: float, page_height: float) -> tuple[CutMark, ...]:
    """Hairline margin tick marks aligned to every active cut line, strictly outside card areas."""
    if not slots:
        return ()
    xs = sorted({round(s.x, 6) for s in slots} | {round(s.x + s.width, 6) for s in slots})
    ys = sorted({round(s.y, 6) for s in slots} | {round(s.y + s.height, 6) for s in slots})
    inset = 0.04
    tick_end = 0.20  # stays inside the 0.25" minimum margin
    marks: list[CutMark] = []
    for x in xs:
        marks.append(CutMark(x, inset, x, tick_end))
        marks.append(CutMark(x, round(page_height - tick_end, 6), x, round(page_height - inset, 6)))
    for y in ys:
        marks.append(CutMark(inset, y, tick_end, y))
        marks.append(CutMark(round(page_width - tick_end, 6), y, round(page_width - inset, 6), y))
    return tuple(marks)


def paginate(
    items: Sequence[Any],
    layout_key: str = DEFAULT_LAYOUT,
    *,
    include_backs: bool = True,
    include_cut_marks: bool = True,
) -> list[PrintPage]:
    """Pack items into front pages and optional horizontally-mirrored duplex back pages."""
    layout = get_layout(layout_key)
    cap = layout.capacity
    pages: list[PrintPage] = []
    for sheet_idx, start in enumerate(range(0, len(items), cap), start=1):
        chunk = items[start:start + cap]
        front_placed = tuple(
            PlacedSlot(slot=layout.slots[i], item=item)
            for i, item in enumerate(chunk)
        )
        front_marks = (
            cut_marks_for_slots([p.slot for p in front_placed], layout.page_width, layout.page_height)
            if include_cut_marks else ()
        )
        pages.append(PrintPage(
            sheet_number=sheet_idx,
            side="front",
            layout=layout,
            placed=front_placed,
            cut_marks=front_marks,
        ))
        if include_backs:
            back_placed = tuple(
                PlacedSlot(slot=mirror_slot(p.slot, layout.page_width), item=p.item)
                for p in front_placed
            )
            back_marks = (
                cut_marks_for_slots([p.slot for p in back_placed], layout.page_width, layout.page_height)
                if include_cut_marks else ()
            )
            pages.append(PrintPage(
                sheet_number=sheet_idx,
                side="back",
                layout=layout,
                placed=back_placed,
                cut_marks=back_marks,
            ))
    return pages

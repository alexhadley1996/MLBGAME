"""Subject-aware photo scoring and card-window framing.

Uses OpenCV Haar cascades when they are installed, then a Pillow/numpy
skin-and-saliency fallback. No network models or API keys. Callers treat a
failed fetch or a missed subject as metadata-only ranking plus a safe
top-weighted crop.
"""
from __future__ import annotations

import threading

from io import BytesIO

# Card geometry from the live .sd-card face.
CARD_W = 320.0
CARD_H = 448.0
BOTTOM_BAND = 142.0
VISIBLE_H = CARD_H - BOTTOM_BAND          # ~306 px of photo above the chart
TOP_CHROME = 48.0                         # logo / medallion strip
FACE_TARGET_X = 50.0
FACE_TARGET_Y = 34.0                      # face sits in the visible window
HEADROOM_PX = 28.0                        # space above cap / helmet / head
ZOOM_MIN = 1.0
ZOOM_MAX = 1.18
ZOOM_WIDE_MAX = 1.45                      # wide/distant shots only
ANALYZE_MAX = 480

FALLBACK = {
    "detected": False,
    "faces": 0,
    "visual": 0.0,
    "focus_x": 50.0,
    "focus_y": 18.0,
    "zoom": 1.0,
    "cx": 0.5,
    "cy": 0.28,
    "fw": 0.0,
    "fh": 0.0,
}

_cascades = None


def fallback_analysis():
    return dict(FALLBACK)


def _clamp(n, lo, hi):
    return lo if n < lo else hi if n > hi else n


def _load_cascades():
    global _cascades
    if _cascades is not None:
        return _cascades
    loaded = []
    try:
        import cv2
        base = getattr(getattr(cv2, "data", None), "haarcascades", "") or ""
        for name in (
            "haarcascade_frontalface_default.xml",
            "haarcascade_profileface.xml",
            "haarcascade_upperbody.xml",
        ):
            path = base + name
            clf = cv2.CascadeClassifier(path)
            if clf is not None and not clf.empty():
                loaded.append((name, clf))
    except Exception:
        loaded = []
    _cascades = loaded
    return _cascades


OPEN_MAX = ANALYZE_MAX * 2          # analysis never needs more pixels than this
OPEN_MAX_PIXELS = 50_000_000         # refuse giant images outright (memory on the free plan)


def open_image(data):
    """Open an image already shrunk for analysis. Converting a 20+ megapixel
    original to RGB at full size takes 70+ MB, and several at once crashed the
    site on Render's 512 MB plan; JPEG draft mode decodes at reduced size."""
    from PIL import Image
    im = Image.open(BytesIO(data))
    w, h = im.size
    if w * h > OPEN_MAX_PIXELS:
        raise ValueError("image too large to analyze")
    im.draft("RGB", (OPEN_MAX, OPEN_MAX))      # JPEG: decode at 1/2, 1/4 or 1/8 scale
    if max(im.size) > OPEN_MAX:
        im.thumbnail((OPEN_MAX, OPEN_MAX))
    return im.convert("RGB")


def _resize_for_detect(im):
    w, h = im.size
    scale = min(1.0, ANALYZE_MAX / float(max(w, h, 1)))
    if scale < 1.0:
        nw, nh = max(1, int(w * scale)), max(1, int(h * scale))
        return im.resize((nw, nh)), scale
    return im, 1.0


_HAAR_LOCK = threading.Lock()


def _haar_boxes(im):
    """Return face/upper-body boxes in analysis-image pixels."""
    cascades = _load_cascades()
    if not cascades:
        return [], []
    try:
        import cv2
        import numpy as np
    except Exception:
        return [], []
    arr = np.array(im)
    gray = cv2.cvtColor(arr, cv2.COLOR_RGB2GRAY)
    gray = cv2.equalizeHist(gray)
    faces, bodies = [], []
    min_face = max(18, int(min(im.size) * 0.06))
    for name, clf in cascades:
        try:
            with _HAAR_LOCK:
                found = clf.detectMultiScale(
                    gray, scaleFactor=1.12, minNeighbors=4,
                    minSize=(min_face, min_face) if "face" in name else (min_face, int(min_face * 1.4)),
                )
        except Exception:
            continue
        boxes = [(int(x), int(y), int(w), int(h)) for x, y, w, h in found]
        if "profile" in name:
            try:
                flipped = cv2.flip(gray, 1)
                with _HAAR_LOCK:
                    extra = clf.detectMultiScale(
                        flipped, scaleFactor=1.12, minNeighbors=4,
                        minSize=(min_face, min_face),
                    )
                iw = gray.shape[1]
                boxes.extend((int(iw - x - w), int(y), int(w), int(h)) for x, y, w, h in extra)
            except Exception:
                pass
        if "upperbody" in name:
            bodies.extend(boxes)
        else:
            faces.extend(boxes)
    return _dedupe_boxes(faces), _dedupe_boxes(bodies)


def _dedupe_boxes(boxes, iou=0.45):
    kept = []
    for box in sorted(boxes, key=lambda b: b[2] * b[3], reverse=True):
        if all(_iou(box, other) < iou for other in kept):
            kept.append(box)
    return kept


def _iou(a, b):
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    x1, y1 = max(ax, bx), max(ay, by)
    x2, y2 = min(ax + aw, bx + bw), min(ay + ah, by + bh)
    inter = max(0, x2 - x1) * max(0, y2 - y1)
    union = aw * ah + bw * bh - inter
    return inter / union if union else 0.0


def _skin_mask(im):
    import numpy as np
    arr = np.asarray(im).astype("int16")
    r, g, b = arr[:, :, 0], arr[:, :, 1], arr[:, :, 2]
    y = 0.299 * r + 0.587 * g + 0.114 * b
    cb = 128 - 0.168736 * r - 0.331264 * g + 0.5 * b
    cr = 128 + 0.5 * r - 0.418688 * g - 0.081312 * b
    skin = (y > 50) & (cb >= 77) & (cb <= 135) & (cr >= 130) & (cr <= 180)
    # Drop near-white highlights that trip the chroma window.
    skin &= ~((r > 235) & (g > 235) & (b > 235))
    return skin


def _headlike_blobs(blobs, sw, sh):
    """Keep compact upper-frame skin regions that can plausibly be a head."""
    heads = []
    for x, y, w, h, frac in blobs:
        if w < 7 or h < 7:
            continue
        if y > sh * 0.74:
            continue
        aspect = h / float(max(w, 1))
        if aspect < 0.5 or aspect > 2.6:
            continue
        if frac > 0.18:
            continue
        if w > sw * 0.62 or h > sh * 0.58:
            continue
        heads.append((x, y, w, h, frac))
    heads.sort(key=lambda b: b[4], reverse=True)
    return heads


def _skin_blobs(mask):
    """Skin regions sorted by area, largest first: (x, y, w, h, area_frac)."""
    import numpy as np
    if mask is None or not mask.any():
        return []
    h, w = mask.shape
    min_area = max(12, int(0.0007 * w * h))
    blobs = []
    try:
        import cv2
        n, _labels, stats, _cent = cv2.connectedComponentsWithStats(
            mask.astype("uint8"), connectivity=8)
        for i in range(1, n):
            x, y, bw, bh, area = (int(stats[i, j]) for j in range(5))
            if area < min_area:
                continue
            blobs.append((x, y, bw, bh, area / float(w * h)))
    except Exception:
        region = _largest_region(mask)
        if region:
            blobs.append(region)
    blobs.sort(key=lambda b: b[4], reverse=True)
    return blobs


def _largest_region(mask):
    """Largest connected True region as (x, y, w, h, area_frac)."""
    import numpy as np
    if mask is None or not mask.any():
        return None
    try:
        import cv2
        n, _labels, stats, _cent = cv2.connectedComponentsWithStats(
            mask.astype("uint8"), connectivity=8)
        best = None
        h, w = mask.shape
        min_area = max(12, int(0.0007 * w * h))
        for i in range(1, n):
            x, y, bw, bh, area = (int(stats[i, j]) for j in range(5))
            if area < min_area:
                continue
            if best is None or area > best[4]:
                best = (x, y, bw, bh, area)
        if not best:
            return None
        x, y, bw, bh, area = best
        return x, y, bw, bh, area / float(w * h)
    except Exception:
        ys, xs = np.where(mask)
        if len(xs) < 16:
            return None
        x0, x1 = int(xs.min()), int(xs.max())
        y0, y1 = int(ys.min()), int(ys.max())
        area = int(mask.sum())
        h, w = mask.shape
        return x0, y0, max(1, x1 - x0 + 1), max(1, y1 - y0 + 1), area / float(w * h)


def _saliency_box(im):
    """High-contrast region, used when faces and skin both miss."""
    import numpy as np
    arr = np.asarray(im.convert("L")).astype("float32")
    gy, gx = np.gradient(arr)
    mag = np.hypot(gx, gy)
    if mag.size == 0:
        return None
    thresh = float(np.percentile(mag, 82))
    mask = mag >= max(thresh, 8.0)
    # Prefer the upper 78% so dirt/grass at the bottom does not win.
    cut = int(mask.shape[0] * 0.78)
    mask[cut:] = False
    return _largest_region(mask)


def detect_subject(im):
    """Locate the primary player region. Coordinates are fractions of the image."""
    small, _scale = _resize_for_detect(im)
    sw, sh = small.size
    faces, bodies = _haar_boxes(small)
    method = "none"
    face_count = len(faces)
    box = None

    if faces:
        # Prefer a large face that is not glued to the extreme edge.
        def face_rank(b):
            x, y, w, h = b
            area = w * h
            edge = 0
            if x <= 1 or y <= 1 or x + w >= sw - 1:
                edge = 1
            return (area, -edge, -abs((x + w / 2) / sw - 0.5))
        box = max(faces, key=face_rank)
        method = "face"
    elif bodies:
        x, y, w, h = max(bodies, key=lambda b: b[2] * b[3])
        # Upper-body cascade is torso-heavy; treat the top third as the head.
        box = (x + int(w * 0.22), y, int(w * 0.56), max(8, int(h * 0.38)))
        method = "body"
        face_count = 1
    else:
        skin_mask = _skin_mask(small)
        blobs = _headlike_blobs(_skin_blobs(skin_mask), sw, sh)
        skin = blobs[0] if blobs else None
        if skin and skin[4] >= 0.0007:
            x, y, w, h, _frac = skin
            # Skin blobs often include arms; keep the upper portion as the head.
            box = (x, y, w, max(8, int(h * 0.62)))
            method = "skin"
            primary = skin[4]
            px, py, pw, ph, _pf = skin
            pcx, pcy = px + pw / 2, py + ph / 2
            extras = []
            for b in blobs[1:]:
                if b[4] < max(0.0016, primary * 0.35):
                    continue
                bcx, bcy = b[0] + b[2] / 2, b[1] + b[3] / 2
                if abs(bcx - pcx) < max(pw, b[2]) * 1.2 and abs(bcy - pcy) < max(ph, b[3]) * 1.2:
                    continue
                extras.append(b)
            face_count = 1 + len(extras)
        else:
            sal = _saliency_box(small)
            if sal:
                x, y, w, h, _frac = sal
                box = (x, y, w, h)
                method = "saliency"
                face_count = 1

    if not box:
        return {
            "detected": False, "faces": 0, "method": "none",
            "cx": 0.5, "cy": 0.28, "fw": 0.0, "fh": 0.0,
            "x": 0.25, "y": 0.08, "w": 0.5, "h": 0.4,
        }

    x, y, w, h = box
    # Expand to a head-and-torso window used for framing.
    torso_h = min(sh - y, int(h * (2.6 if method == "face" else 2.1)))
    torso_w = min(sw, int(w * 1.7))
    tx = int(_clamp(x + w / 2 - torso_w / 2, 0, sw - torso_w))
    cx = (x + w / 2) / sw
    cy = (y + h / 2) / sh
    return {
        "detected": True,
        "faces": face_count if method == "face" else max(face_count, 1),
        "method": method,
        "cx": float(cx),
        "cy": float(cy),
        "fw": float(w) / sw,
        "fh": float(h) / sh,
        "x": float(tx) / sw,
        "y": float(y) / sh,
        "w": float(torso_w) / sw,
        "h": float(torso_h) / sh,
        "face_box": (x / sw, y / sh, w / sw, h / sh),
    }


def visual_score(subject, image_size=None):
    """Composition bonus/penalty added to the metadata score."""
    if not subject or not subject.get("detected"):
        return 0.0
    score = 0.0
    faces = int(subject.get("faces") or 0)
    fh = float(subject.get("fh") or 0)
    fw = float(subject.get("fw") or 0)
    cx = float(subject.get("cx") or 0.5)
    cy = float(subject.get("cy") or 0.3)
    method = subject.get("method") or ""

    if faces >= 3:
        score -= 12
    elif faces == 2:
        score -= 6
    elif faces == 1:
        score += 5

    # Face height as a fraction of the photo. Cards want a clear head/torso.
    if fh <= 0:
        score -= 2
    elif fh < 0.045:
        score -= 10
    elif fh < 0.07:
        score -= 5
    elif fh <= 0.28:
        score += 6
    elif fh <= 0.42:
        score += 3
    else:
        score -= 1

    if fw and (fw < 0.04):
        score -= 3

    # Edge clipping: face too close to the left/right/top border.
    face = subject.get("face_box")
    if face:
        x, y, w, h = face
        if x < 0.02 or x + w > 0.98:
            score -= 5
        if y < 0.01:
            score -= 3
        if y + h > 0.92:
            score -= 4

    # Mild preference for a subject already near the middle of the future crop.
    score += max(0.0, 2.5 - abs(cx - 0.5) * 6)
    if cy > 0.72:
        score -= 4
    elif cy < 0.55:
        score += 1.5

    if method == "face":
        score += 2
    elif method == "saliency":
        score -= 4
        if fh >= 0.10:
            # Contrast blobs often swallow a whole distant player and look
            # "well sized"; treat that as a weaker detection.
            score -= 4

    subj_h = float(subject.get("h") or 0)
    face_area = max(0.0, fw) * max(0.0, fh)
    if image_size:
        iw, ih = image_size
        wide = bool(iw and ih and iw >= ih * 1.12)
        if iw and ih and ih >= iw:
            score += 1.0
        # Wide crowd/scoreboard shots with a tiny low player should lose to
        # closer game-action photos whenever those exist.
        if wide and (fh < 0.08 or face_area < 0.006 or subj_h < 0.16):
            score -= 12
        if wide and cy >= 0.58:
            score -= 8
        if cy >= 0.62 and (fh < 0.10 or subj_h < 0.18):
            score -= 10
    elif cy >= 0.62 and fh < 0.10:
        score -= 8
    return round(score, 2)


def _cover_scale(im_w, im_h, zoom=1.0):
    scale = max(CARD_W / float(im_w), CARD_H / float(im_h)) * float(zoom)
    return scale


def _object_position(im_w, im_h, subj_x, subj_y, target_x, target_y, zoom=1.0):
    """object-position % that places image point (subj_x, subj_y) near the target."""
    scale = _cover_scale(im_w, im_h, zoom=1.0)
    dw, dh = im_w * scale, im_h * scale
    overflow_x = dw - CARD_W
    overflow_y = dh - CARD_H
    sx, sy = subj_x * dw, subj_y * dh
    tx, ty = (target_x / 100.0) * CARD_W, (target_y / 100.0) * CARD_H
    if overflow_x <= 0.5:
        pos_x = 50.0
    else:
        offset_x = _clamp(sx - tx, 0.0, overflow_x)
        pos_x = 100.0 * offset_x / overflow_x
    if overflow_y <= 0.5:
        pos_y = float(target_y)
    else:
        offset_y = _clamp(sy - ty, 0.0, overflow_y)
        pos_y = 100.0 * offset_y / overflow_y
    return pos_x, pos_y, scale, dw, dh


def _smooth_focus_x(pos_x, cx, fw=0.12):
    """Keep centered portraits near 50%; shift only when the player is off-center."""
    cx = float(cx)
    # A subject already near the middle of the photo should not peg at 0/100
    # just because cover-fit overflow is only a few dozen pixels.
    if 0.40 <= cx <= 0.60:
        return round(_clamp(50.0 + (cx - 0.5) * 36.0, 44.0, 56.0), 1)
    # Ease moderate offsets so the crop slides instead of jumping to an edge.
    if 0.22 <= cx <= 0.78:
        eased = 50.0 + (float(pos_x) - 50.0) * 0.82
        return round(_clamp(eased, 14.0, 86.0), 1)
    # Truly off-center: follow the crop, but leave a little margin unless the
    # face itself sits on the image edge.
    lo, hi = 4.0, 96.0
    if cx <= 0.08 or (cx - fw / 2) <= 0.02:
        lo = 0.0
    if cx >= 0.92 or (cx + fw / 2) >= 0.98:
        hi = 100.0
    return round(_clamp(pos_x, lo, hi), 1)


def compute_framing(im_w, im_h, subject=None):
    """Focal x/y percentages and a gentle zoom for the 320×448 card window."""
    im_w = max(1, int(im_w))
    im_h = max(1, int(im_h))
    if not subject or not subject.get("detected"):
        return {"focus_x": 50.0, "focus_y": 18.0, "zoom": 1.0}

    cx = float(subject.get("cx") or 0.5)
    cy = float(subject.get("cy") or 0.28)
    fh = float(subject.get("fh") or 0.12)
    face_top = float((subject.get("face_box") or (cx, cy - fh / 2, 0, fh))[1])

    pos_x, pos_y, scale, dw, dh = _object_position(
        im_w, im_h, cx, cy, FACE_TARGET_X, FACE_TARGET_Y, zoom=1.0)
    fw = float(subject.get("fw") or 0.12)
    pos_x = _smooth_focus_x(pos_x, cx, fw)

    face_px = fh * im_h * scale
    torso_h = float(subject.get("h") or 0)
    wide = im_w >= im_h * 1.12
    distant = fh < 0.09 or face_px < 26
    # Lift only wide shots. A tall medium/portrait frame already fills the
    # card; panning those to 100% would crop the helmet.
    low = wide and (cy >= 0.55 or face_top >= 0.52)
    zoom_cap = ZOOM_WIDE_MAX if (wide and (distant or low)) else ZOOM_MAX

    # Portraits and medium shots that already fill the window stay at 1.00×.
    zoom = 1.0
    well_framed = (not wide) and (face_px >= 34 or torso_h >= 0.36 or fh >= 0.16)
    if not well_framed and 0 < face_px < 30:
        zoom = _clamp(32.0 / face_px, ZOOM_MIN, zoom_cap)
    if not well_framed and 0 < face_px < 20:
        zoom = zoom_cap
    # Wide shots have little/no vertical overflow after cover-fit, so a low
    # player needs extra zoom before we can pan down into the visible window.
    if wide and low:
        target = 0.52
        need = (1.0 - target) / max(0.08, 1.0 - cy)
        zoom = max(zoom, _clamp(need, ZOOM_MIN, ZOOM_WIDE_MAX))

    overflow_y = dh - CARD_H
    # A low subject must be panned into the visible top ~67% of the card.
    # Higher focus_y shows more of the lower photo, which lifts the player
    # above the chart band. Tracking cy alone would leave him at cy% of the card.
    if low:
        target = 0.46
        z = max(zoom, 1.0)
        # After enlarging by z and panning with focus_y:
        # face_on_card/CARD_H = cy*z + (1-z)*focus_y
        # solve for focus_y that puts the face near the target.
        if z > 1.001:
            need_y = (cy * z - target) / (z - 1.0)
            pos_y = _clamp(need_y * 100.0, max(55.0, cy * 100.0), 100.0)
        else:
            pos_y = _clamp(cy * 100.0, 55.0, 92.0)
    elif overflow_y <= 0.5:
        pos_y = FACE_TARGET_Y
    else:
        pos_y = _clamp(pos_y, 18.0, 62.0)

    # After cover, keep the head below the top chrome and above the chart band.
    headroom = HEADROOM_PX
    face_top_px = face_top * im_h * scale
    offset_y = 0.0 if overflow_y <= 0.5 else (min(pos_y, 100.0) / 100.0) * overflow_y
    face_top_on_card = face_top_px - offset_y
    if (not low) and face_top_on_card < headroom and overflow_y > 0.5:
        need = headroom - face_top_on_card
        offset_y = _clamp(offset_y - need, 0.0, overflow_y)
        pos_y = 100.0 * offset_y / overflow_y
        face_top_on_card = face_top_px - offset_y
    face_bottom_on_card = (face_top + fh) * im_h * scale - offset_y
    if (not low) and face_bottom_on_card > VISIBLE_H - 8 and overflow_y > 0.5:
        overflow_shift = face_bottom_on_card - (VISIBLE_H - 18)
        new_offset = _clamp(offset_y + overflow_shift, 0.0, overflow_y)
        new_top = face_top_px - new_offset
        if new_top >= headroom:
            pos_y = 100.0 * new_offset / overflow_y

    # Portrait/medium zoom can still clip a high cap; wide low shots keep zoom
    # so the player can be lifted above the chart band.
    if zoom > 1.001 and not (wide and low):
        grown_top = FACE_TARGET_Y / 100.0 * CARD_H - (fh * im_h * scale * zoom) / 2.0
        if grown_top < headroom or face_top < 0.10:
            zoom = 1.0
        else:
            pos_x, _py, _s, _dw, _dh = _object_position(
                im_w, im_h, cx, cy, FACE_TARGET_X, FACE_TARGET_Y, zoom=1.0)
            pos_x = _smooth_focus_x(pos_x, cx, fw)

    if not low:
        pos_y = _clamp(pos_y, 18.0, 62.0)

    return {
        "focus_x": round(_clamp(pos_x, 0.0, 100.0), 1),
        "focus_y": round(_clamp(pos_y, 0.0, 100.0), 1),
        "zoom": round(_clamp(zoom, ZOOM_MIN, zoom_cap), 3),
    }


def analyze_image(im):
    subject = detect_subject(im)
    visual = visual_score(subject, im.size)
    framing = compute_framing(im.size[0], im.size[1], subject)
    out = fallback_analysis()
    out.update(subject)
    out.update(framing)
    out["visual"] = visual
    out["detected"] = bool(subject.get("detected"))
    return out


def analyze_bytes(data):
    if not data:
        return fallback_analysis()
    try:
        im = open_image(data)
    except Exception:
        return fallback_analysis()
    try:
        return analyze_image(im)
    except Exception:
        return fallback_analysis()


def framing_from_mapping(row, default=None):
    """Normalize stored framing values for templates and JSON."""
    base = dict(default or FALLBACK)
    if not row:
        return {
            "focus_x": float(base["focus_x"]),
            "focus_y": float(base["focus_y"]),
            "zoom": float(base["zoom"]),
        }
    try:
        x = float(row.get("focus_x"))
        y = float(row.get("focus_y"))
        z = float(row.get("zoom") if row.get("zoom") is not None else 1.0)
    except (TypeError, ValueError):
        return {
            "focus_x": float(base["focus_x"]),
            "focus_y": float(base["focus_y"]),
            "zoom": float(base["zoom"]),
        }
    return {
        "focus_x": round(_clamp(x, 0.0, 100.0), 1),
        "focus_y": round(_clamp(y, 0.0, 100.0), 1),
        "zoom": round(_clamp(z, ZOOM_MIN, ZOOM_WIDE_MAX), 3),
    }


def css_for_focus(mode, framing=None):
    """Inline style for the card photo. Manual top/center ignore auto framing."""
    mode = (mode or "auto").strip().lower()
    if mode == "center":
        return "object-position: center center; --photo-x: 50%; --photo-y: 50%; --photo-zoom: 1;"
    if mode == "top":
        return "object-position: center top; --photo-x: 50%; --photo-y: 0%; --photo-zoom: 1;"
    fr = framing_from_mapping(framing)
    x, y, z = fr["focus_x"], fr["focus_y"], fr["zoom"]
    return (f"object-position: {x}% {y}%; --photo-x: {x}%; --photo-y: {y}%; "
            f"--photo-xn: {x / 100.0:.4f}; --photo-yn: {y / 100.0:.4f}; "
            f"--photo-zoom: {z};")

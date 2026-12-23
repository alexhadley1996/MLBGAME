import io
import os

os.environ.setdefault("DATA_MODE", "fixtures")

from PIL import Image, ImageDraw


def _jpeg(im):
    buf = io.BytesIO()
    im.save(buf, format="JPEG", quality=90)
    return buf.getvalue()


def _player(w, h, cx, cy, face=28, group=False):
    im = Image.new("RGB", (w, h), (46, 110, 52))
    d = ImageDraw.Draw(im)

    def one(x, y, f):
        d.ellipse((x - f, y - f, x + f, y + int(f * 1.15)), fill=(214, 164, 122))
        d.rectangle((x - int(f * 1.3), y + f, x + int(f * 1.3), y + int(f * 3.2)), fill=(20, 40, 90))
        d.ellipse((x - int(f * 1.15), y - int(f * 1.25), x + int(f * 1.15), y - int(f * 0.15)),
                  fill=(18, 28, 48))

    one(cx, cy, face)
    if group:
        one(max(face + 5, cx - 90), cy + 10, max(8, face - 4))
        one(min(w - face - 5, cx + 95), cy + 6, max(8, face - 2))
    return im


def test_no_face_means_clean_top_crop():
    """Shapes that only look like a player (no real face detection) aren't guessed at."""
    from webapp import photoframe
    im = _player(640, 360, 500, 90, face=22)
    subject = photoframe.detect_subject(im)
    assert not subject["detected"] and subject["faces"] == 0
    got = photoframe.analyze_image(im)
    assert (got["focus_x"], got["focus_y"], got["zoom"]) == (50.0, 18.0, 1.0)


def test_face_detection_drives_framing(monkeypatch):
    from webapp import photoframe
    im = _player(640, 360, 500, 90, face=22)
    # a real detector hit near the right edge (in analysis-image pixels)
    monkeypatch.setattr(photoframe, "_haar_boxes", lambda small: ([(380, 50, 30, 30)], []))
    subject = photoframe.detect_subject(im)
    assert subject["detected"] and subject["method"] == "face" and subject["faces"] == 1
    assert subject["cx"] > 0.7
    assert photoframe.analyze_image(im)["focus_x"] > 60

def test_tiny_face_is_zoomed(monkeypatch):
    from webapp import photoframe
    im = _player(800, 450, 700, 80, face=12)
    monkeypatch.setattr(photoframe, "_haar_boxes", lambda small: ([(400, 40, 8, 8)], []))
    tiny = photoframe.analyze_image(im)
    monkeypatch.setattr(photoframe, "_haar_boxes", lambda small: ([(200, 60, 60, 60)], []))
    close = photoframe.analyze_image(im)
    assert tiny["detected"] and close["detected"]
    assert tiny["zoom"] >= close["zoom"]

def test_group_shot_counts_faces(monkeypatch):
    from webapp import photoframe
    im = _player(640, 360, 320, 140, face=18, group=True)
    monkeypatch.setattr(photoframe, "_haar_boxes",
                        lambda small: ([(100, 60, 30, 30), (300, 64, 30, 30)], []))
    assert photoframe.analyze_image(im)["faces"] >= 2

def test_framing_math_clamps_zoom_and_keeps_face_in_window():
    from webapp import photoframe
    subject = {
        "detected": True, "cx": 0.5, "cy": 0.22, "fh": 0.08, "fw": 0.08,
        "h": 0.28, "face_box": (0.46, 0.18, 0.08, 0.08),
    }
    framing = photoframe.compute_framing(1200, 800, subject)
    assert 0 <= framing["focus_x"] <= 100
    assert 0 <= framing["focus_y"] <= 100
    assert photoframe.ZOOM_MIN <= framing["zoom"] <= photoframe.ZOOM_WIDE_MAX
    fallback = photoframe.compute_framing(1200, 800, {"detected": False})
    assert fallback == {"focus_x": 50.0, "focus_y": 18.0, "zoom": 1.0}


def test_unreadable_bytes_fall_back_safely():
    from webapp import photoframe
    missed = photoframe.analyze_bytes(b"not-an-image")
    assert missed["detected"] is False
    assert missed["visual"] == 0
    assert missed["zoom"] == 1.0
    empty = photoframe.analyze_bytes(b"")
    assert empty["detected"] is False


def test_css_manual_focus_ignores_auto_values():
    from webapp import photoframe
    auto = photoframe.css_for_focus("auto", {"focus_x": 82, "focus_y": 24, "zoom": 1.15})
    assert "82.0%" in auto and "1.15" in auto
    top = photoframe.css_for_focus("top", {"focus_x": 82, "focus_y": 24, "zoom": 1.2})
    assert "center top" in top
    center = photoframe.css_for_focus("center", {"focus_x": 82, "focus_y": 24, "zoom": 1.2})
    assert "center center" in center


def test_analyze_jpeg_round_trip(monkeypatch):
    from webapp import photoframe
    data = _jpeg(_player(640, 360, 500, 90, face=22))
    got = photoframe.analyze_bytes(data)
    assert not got["detected"] and got["focus_y"] == 18.0       # no face: top-weighted crop
    monkeypatch.setattr(photoframe, "_haar_boxes", lambda small: ([(380, 50, 30, 30)], []))
    assert photoframe.analyze_bytes(data)["detected"]

def test_centered_portrait_stays_near_fifty_and_does_not_zoom():
    from webapp import photoframe
    subject = {
        "detected": True, "cx": 0.54, "cy": 0.24, "fh": 0.22, "fw": 0.20,
        "h": 0.55, "w": 0.40, "face_box": (0.44, 0.13, 0.20, 0.22),
    }
    framing = photoframe.compute_framing(330, 422, subject)
    assert 44 <= framing["focus_x"] <= 56
    assert framing["zoom"] == 1.0
    assert framing["focus_y"] <= 40


def test_headroom_blocks_aggressive_zoom():
    from webapp import photoframe
    subject = {
        "detected": True, "cx": 0.68, "cy": 0.18, "fh": 0.07, "fw": 0.08,
        "h": 0.22, "w": 0.18, "face_box": (0.64, 0.08, 0.08, 0.07),
    }
    framing = photoframe.compute_framing(330, 390, subject)
    assert framing["zoom"] <= photoframe.ZOOM_MAX
    assert framing["zoom"] < 1.42
    assert framing["focus_y"] <= 40


def test_low_in_frame_subject_pans_down_above_chart_band():
    from webapp import photoframe
    subject = {
        "detected": True, "cx": 0.31, "cy": 0.69, "fh": 0.047, "fw": 0.062,
        "h": 0.10, "w": 0.11, "face_box": (0.28, 0.67, 0.062, 0.047),
    }
    framing = photoframe.compute_framing(1024, 768, subject)
    assert framing["focus_y"] >= 65
    assert framing["focus_x"] < 40
    assert 1.18 < framing["zoom"] <= photoframe.ZOOM_WIDE_MAX
    # Enlarged-box pan: face_on_card/CARD_H = cy*z + (1-z)*focus_y
    z = framing["zoom"]
    face_frac = 0.69 * z + (1.0 - z) * (framing["focus_y"] / 100.0)
    assert face_frac * photoframe.CARD_H < photoframe.VISIBLE_H - 8


def test_distant_crowd_wide_shot_scores_below_close_action():
    from webapp import photoframe
    distant = {
        "detected": True, "faces": 1, "method": "body",
        "cx": 0.31, "cy": 0.69, "fw": 0.06, "fh": 0.047,
        "h": 0.10, "w": 0.11, "face_box": (0.28, 0.67, 0.06, 0.047),
    }
    close = {
        "detected": True, "faces": 1, "method": "face",
        "cx": 0.52, "cy": 0.28, "fw": 0.22, "fh": 0.20,
        "h": 0.52, "w": 0.38, "face_box": (0.41, 0.18, 0.22, 0.20),
    }
    distant_score = photoframe.visual_score(distant, (1024, 768))
    close_score = photoframe.visual_score(close, (960, 1229))
    assert distant_score < close_score
    assert distant_score < 0
    assert close_score > 8

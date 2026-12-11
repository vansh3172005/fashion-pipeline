"""Exact-photo duplicate trim, with fake embedders (no models, no photos needed)."""
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pipeline.image_dedupe import choose, norm_title  # noqa: E402


def item(id_, title, photo, **kw):
    it = {"id": id_, "site": "s", "title": title, "department": "topwear", "primary_style": "minimalist",
          "category": "polo", "color": "red", "pattern": "solid", "fit": "regular", "sizes": ["M"],
          "sizes_available": ["M"], "available": True, "_photo": photo}
    it.update(kw)
    return it


def vec(key, n):
    rng = np.random.default_rng(abs(hash(key)) % 2**32)
    v = rng.normal(size=n)
    return v / np.linalg.norm(v)


def fake_image(paths):
    """Path string = picture: same string -> identical vector and hash."""
    return (np.array([vec(p, 16) for p in paths]),
            [(vec(p, 64) > 0).astype(np.uint8) for p in paths])


def fake_text(texts):
    return np.array([vec(t.split(".")[0].lower(), 16) for t in texts])


def fake_pixels(a, b):
    """Same picture name -> same colours, otherwise clearly different."""
    return 0.0 if a == b else 20.0


def go(items, pixels=fake_pixels):
    return choose(items, {i["id"]: i["_photo"] for i in items}, fake_text, fake_image, pixels)


def test_same_photo_same_title_removed_even_if_style_differs():
    keep, drop, _ = go([item("a:1", "Travel Polo", "p1"), item("b:1", "Travel Polo", "p1", primary_style="sporty")])
    assert len(drop) == 1


def test_same_photo_different_title_kept():
    _, drop, _ = go([item("a:1", "Angel Wings Hoodie", "p1"), item("a:2", "Scorpion Hoodie", "p1")])
    assert not drop


def test_different_photo_kept():
    _, drop, _ = go([item("a:1", "Travel Polo", "p1"), item("a:2", "Travel Polo", "p2")])
    assert not drop


def test_colour_variant_sharing_photo_kept():
    items = [item("a:1", "Green Floral Tunic", "p1", color="green"),
             item("a:2", "Purple Floral Tunic", "p1", color="purple")]
    same_text = lambda texts: np.array([vec("x", 16) for _ in texts])  # text similarity 1.0
    _, drop, _ = choose(items, {i["id"]: i["_photo"] for i in items}, same_text, fake_image, fake_pixels)
    assert not drop
    items[1]["color"] = "green"  # same label -> now a duplicate
    _, drop, _ = choose(items, {i["id"]: i["_photo"] for i in items}, same_text, fake_image, fake_pixels)
    assert len(drop) == 1


def test_photo_shared_by_many_ignored():
    _, drop, _ = go([item(f"a:{n}", "Logo Tee", "logo") for n in range(5)])
    assert not drop


def test_keeps_more_complete_and_different_departments_not_compared():
    full = item("a:1", "Travel Polo", "p1", fabric="cotton")
    sparse = item("b:1", "Travel Polo", "p1")
    keep, _, _ = go([sparse, full])
    assert [i["id"] for i in keep] == ["a:1"]
    _, drop, _ = go([item("a:1", "Travel Polo", "p1"), item("b:1", "Travel Polo", "p1", department="bottomwear")])
    assert not drop


def test_norm_title():
    assert norm_title("The AM:PM Pants!") == "the am pm pants"


def test_same_template_in_another_colour_kept():
    # hash + image vector identical (colour-blind) but pixels differ -> colour variant, kept
    items = [item("a:1", "Travel Polo", "p1"), item("a:2", "Travel Polo", "p1")]
    _, drop, _ = go(items, pixels=lambda a, b: 21.3)
    assert not drop

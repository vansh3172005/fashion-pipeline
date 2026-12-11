"""Text-vector duplicate trim, with a fake embedder (no model needed)."""
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pipeline.text_dedupe import choose, text  # noqa: E402


def item(id_, title, **kw):
    it = {"id": id_, "site": "s", "title": title, "department": "topwear", "primary_style": "minimalist",
          "category": "polo", "color": "beige", "pattern": "solid", "fit": "regular", "fabric": "cotton",
          "sleeve_length": "short", "neckline": "polo collar", "sizes": ["M"], "sizes_available": ["M"],
          "available": True}
    it.update(kw)
    return it


def fake_embed(texts):
    """Vectors from the title only: same title -> similarity 1, otherwise ~0."""
    out = []
    for t in texts:
        rng = np.random.default_rng(abs(hash(t.split(".")[0])) % 2**32)
        v = rng.normal(size=32)
        out.append(v / np.linalg.norm(v))
    return np.array(out)


def test_identical_text_same_colour_is_removed():
    keep, drop, pairs = choose([item("a:1", "Core Lab Polo"), item("b:1", "Core Lab Polo")], fake_embed)
    assert len(drop) == 1 and pairs[0][2] > 0.99


def test_colour_variants_are_never_compared():
    _, drop, _ = choose([item("a:1", "Core Lab Polo", color="beige"),
                         item("b:1", "Core Lab Polo", color="khaki")], fake_embed)
    assert not drop


def test_different_style_or_category_not_compared():
    _, drop, _ = choose([item("a:1", "Core Lab Polo"), item("b:1", "Core Lab Polo", primary_style="classic")],
                        fake_embed)
    assert not drop
    _, drop, _ = choose([item("a:1", "Core Lab Polo"), item("b:1", "Core Lab Polo", category="tshirt")],
                        fake_embed)
    assert not drop


def test_dissimilar_titles_kept():
    _, drop, _ = choose([item("a:1", "Core Lab Polo"), item("b:1", "Crochet Knit Polo")], fake_embed)
    assert not drop


def test_missing_colour_and_non_clothes_untouched():
    _, drop, _ = choose([item("a:1", "X", color=None), item("b:1", "X", color=None)], fake_embed)
    assert not drop
    _, drop, _ = choose([item("a:1", "X", department="footwear"), item("b:1", "X", department="footwear")],
                        fake_embed)
    assert not drop


def test_keeps_the_more_complete_item():
    sparse = item("a:1", "Core Lab Polo", occasion=None, secondary_color=None)
    full = item("b:1", "Core Lab Polo", occasion="casual", secondary_color="white")
    keep, _, _ = choose([sparse, full], fake_embed)
    assert [i["id"] for i in keep] == ["b:1"]


def test_text_includes_title_and_parameters():
    t = text(item("a:1", "Core Lab Polo", wear_types=["polo"]))
    assert t.startswith("Core Lab Polo.") and "colour" not in t and "color: beige" in t and "type: polo" in t

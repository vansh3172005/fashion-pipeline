"""Diversity cap: per style x category x colour, varied picks, department options."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pipeline.diversity_cap import choose, pick  # noqa: E402


def item(id_, dept="topwear", cat="shirt", color="white", style="minimalist", fit="regular", available=True):
    return {"id": id_, "department": dept, "category": cat, "color": color, "primary_style": style,
            "pattern": "solid", "fit": fit, "fabric": "cotton", "sleeve_length": "full", "neckline": "collar",
            "wear_types": [], "available": available, "style_confidence": "high"}


FITS = ("regular", "slim", "oversized", "relaxed")


def varied(prefix, n, **kw):
    return [item(f"{prefix}:{k}", fit=FITS[k % 4], **kw) for k in range(n)]


def test_cap_per_style_category_colour():
    items = varied("a", 8) + varied("b", 8, color="black")
    keep, drop = choose(items, cap=4)
    assert len(keep) == 8 and len(drop) == 8


def test_at_most_per_variety_of_one_kind():
    keep, _ = choose([item(f"a:{n}") for n in range(8)], cap=4, per_variety=3)
    assert len(keep) == 3


def test_picks_spread_over_varieties_and_prefer_in_stock():
    members = ([item(f"r:{n}", fit="regular") for n in range(5)] + [item("s:1", fit="slim"), item("o:1", fit="oversized")]
               + [item("x:1", fit="regular", available=False)])
    chosen = pick(members, cap=4, per_variety=3)
    assert {i["fit"] for i in chosen} == {"regular", "slim", "oversized"}
    assert all(i["available"] for i in chosen)


def test_only_caps_listed_departments_and_keeps_others():
    items = varied("a", 6) + [item(f"f:{n}", dept="footwear", cat="shoes") for n in range(6)]
    keep, _ = choose(items, cap=4, only={"topwear"})
    assert sum(i["department"] == "topwear" for i in keep) == 4
    assert sum(i["department"] == "footwear" for i in keep) == 6


def test_drop_others_removes_unlisted_departments():
    items = varied("a", 6) + [item("f:1", dept="footwear", cat="shoes"),
                                                  item("c:1", dept="accessories", cat="bag")]
    keep, drop = choose(items, cap=4, only={"topwear", "bottomwear", "fullbody"}, drop_others=True)
    assert len(keep) == 4 and all(i["department"] == "topwear" for i in keep)
    assert {"f:1", "c:1"} <= {i["id"] for i in drop}

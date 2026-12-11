"""Look-alike trim: one garment per (style, category, colour, pattern, fit, fabric, sleeve, neckline)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pipeline.lookalike import choose, look  # noqa: E402


def shirt(id_, site="a", **kw):
    it = {"id": id_, "site": site, "department": "topwear", "primary_style": "minimalist",
          "category": "shirt", "color": "black", "pattern": "solid", "fit": "slim", "fabric": "cotton",
          "sleeve_length": "long", "neckline": "collar", "sizes": ["M"], "sizes_available": ["M"],
          "available": True}
    it.update(kw)
    return it


def test_same_look_across_brands_keeps_one():
    keep, drop, groups = choose([shirt("a:1", "jadeblue"), shirt("b:1", "snitch")])
    assert len(keep) == 1 and len(drop) == 1 and len(groups) == 1


def test_different_style_is_not_a_repeat():
    keep, drop, _ = choose([shirt("a:1"), shirt("b:1", primary_style="glam")])
    assert len(drop) == 0


def test_any_differing_parameter_keeps_both():
    for field, value in [("color", "white"), ("pattern", "checked"), ("fit", "regular"),
                         ("fabric", "linen"), ("sleeve_length", "short"), ("neckline", "mandarin collar"),
                         ("category", "tshirt")]:
        _, drop, _ = choose([shirt("a:1"), shirt("b:1", **{field: value})])
        assert not drop, field


def test_different_sub_type_is_not_a_repeat():
    jeans = dict(department="bottomwear", category="jeans", sleeve_length=None, neckline=None)
    _, drop, _ = choose([shirt("a:1", wear_types=["cargo"], **jeans),
                         shirt("b:1", wear_types=["flared", "wide leg"], **jeans),
                         shirt("c:1", **jeans)])
    assert not drop
    _, drop, _ = choose([shirt("a:2", wear_types=["wide leg", "flared"], **jeans),
                         shirt("b:2", wear_types=["flared", "wide leg"], **jeans)])
    assert len(drop) == 1  # same sub-types in another order


def test_missing_required_detail_never_matches():
    for field in ("color", "pattern", "fit"):
        items = [shirt("a:1", **{field: None}), shirt("b:1", **{field: None})]
        assert look(items[0]) is None
        assert not choose(items)[1], field


def test_footwear_and_accessories_untouched():
    shoes = [shirt(f"s:{n}", department="footwear", category="shoes") for n in range(3)]
    assert not choose(shoes)[1]


def test_keeps_most_complete_then_most_sizes():
    sparse = shirt("a:1", secondary_color=None, occasion=None)
    full = shirt("b:1", secondary_color="white", occasion="casual")
    keep, _, _ = choose([sparse, full])
    assert [i["id"] for i in keep] == ["b:1"]
    few = shirt("a:2", sizes_available=["M"])
    many = shirt("b:2", sizes_available=["S", "M", "L"])
    keep, _, _ = choose([few, many])
    assert [i["id"] for i in keep] == ["b:2"]


def test_case_of_colour_does_not_split_a_group():
    _, drop, _ = choose([shirt("a:1", color="Black"), shirt("b:1", color="black")])
    assert len(drop) == 1

"""Tests voor templates (negconv/templates.py). Geen scans nodig."""
import json
import os
import shutil
import sys
import tempfile

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from negconv import processing as P  # noqa: E402
from negconv.templates import TEMPLATE_FIELDS, TemplateStore, apply_template  # noqa: E402


def _store():
    d = tempfile.mkdtemp(prefix="tpl_")
    return d, TemplateStore(os.path.join(d, "sub", "templates.json"))


def test_save_load_without_film_base_and_crop():
    d, st = _store()
    s = P.EditSettings(rotation=2, flip=True, crop=(0.1, 0.1, 0.9, 0.9), crop_manual=True,
                       film_base=(0.4, 0.2, 0.1), base_source="picked", exposure=0.3, cc_m=2,
                       curve_g=((0.0, 0.0), (0.5, 0.55), (1.0, 1.0)), clarity=0.2)
    st.save("Portra 400", s)
    again = TemplateStore(st.path)  # nieuwe sessie
    assert again.names() == ["Portra 400"]
    v = again.get("Portra 400")
    assert "film_base" not in v and "crop" not in v and "base_source" not in v
    assert v["exposure"] == 0.3 and v["cc_m"] == 2 and v["flip"] is True
    assert v["curve_g"] == ((0.0, 0.0), (0.5, 0.55), (1.0, 1.0))
    assert set(v) == set(TEMPLATE_FIELDS)
    again.delete("Portra 400")
    assert TemplateStore(st.path).names() == []
    shutil.rmtree(d)


def test_apply_keeps_film_base_and_crop_content():
    rng = np.random.default_rng(5)
    img = rng.random((8, 12, 3)).astype(np.float32)
    s = P.EditSettings(rotation=0, flip=False, crop=(0.1, 0.25, 0.7, 0.75),
                       film_base=(0.3, 0.1, 0.05), base_source="picked", exposure=-0.5)
    before = P.apply_crop(P.oriented(img, s.rotation, s.flip), s.crop)
    tpl = {k: getattr(P.EditSettings(), k) for k in TEMPLATE_FIELDS}
    for rot, flip in ((2, False), (1, True), (3, False), (0, True)):
        t = P.EditSettings(**{**s.__dict__})
        apply_template(t, {**tpl, "rotation": rot, "flip": flip, "exposure": 0.4})
        assert t.film_base == s.film_base and t.base_source == "picked"
        assert t.exposure == 0.4
        after = P.apply_crop(P.oriented(img, t.rotation, t.flip), t.crop)
        # zelfde stuk negatief, alleen anders gedraaid/gespiegeld
        back = np.rot90(after[:, ::-1] if flip else after, -rot)
        assert np.array_equal(back, before), (rot, flip)


def test_broken_file_is_ignored():
    d, st = _store()
    os.makedirs(os.path.dirname(st.path), exist_ok=True)
    with open(st.path, "w", encoding="utf-8") as f:
        f.write("{ kapot")
    assert TemplateStore(st.path).names() == []
    with open(st.path, "w", encoding="utf-8") as f:
        json.dump({"templates": {"A": {"exposure": "x", "cc_y": 3}}}, f)
    v = TemplateStore(st.path).get("A")
    assert v["exposure"] == 0.0 and v["cc_y"] == 3  # kapotte waarde = standaard
    shutil.rmtree(d)


if __name__ == "__main__":
    failed = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print("OK  ", name)
            except AssertionError as e:
                failed += 1
                print("FAIL", name, e)
    sys.exit(1 if failed else 0)

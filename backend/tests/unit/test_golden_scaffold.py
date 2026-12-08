from pathlib import Path

import yaml

GOLDEN = Path(__file__).parents[1] / "golden"


def test_example_anchors_file_is_well_formed_and_private_file_is_ignored():
    data = yaml.safe_load((GOLDEN / "anchors.example.yaml").read_text())
    assert data["version"] == 1 and data["anchors"]
    for a in data["anchors"]:
        assert {"title", "stance", "why_in_my_words", "expected_motifs"} <= a.keys()
        assert a["stance"] in {"POSITIVE", "CONTRAST"}
    ignore = (Path(__file__).parents[3] / ".gitignore").read_text()
    assert "backend/tests/golden/anchors.private.yaml" in ignore

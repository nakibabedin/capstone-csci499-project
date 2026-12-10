"""The parser against the synthetic CD4/CD8 reports in output/pdf/blood_test_samples.

Each PDF has a hand-checked .expected.json answer key (see that folder's README).
The parser drops the trailing period of names like "% CD 4 Pos. Lymph." and
prints flags as L/H, so those two fields are compared after normalizing.
"""

import json
from pathlib import Path

import pytest

from lab_parser import parse_lab_report

SAMPLES = Path(__file__).resolve().parents[2] / "output" / "pdf" / "blood_test_samples"
ANSWER_KEYS = sorted(SAMPLES.glob("*.expected.json"))


def test_answer_keys_are_present():
    assert len(ANSWER_KEYS) == 10


@pytest.mark.parametrize("key", ANSWER_KEYS, ids=lambda p: p.name.split(".")[0])
def test_sample_report_matches_answer_key(key):
    expected = json.loads(key.read_text())
    pdf = key.with_name(expected["source_pdf"])
    report, _ = parse_lab_report(pdf.read_bytes(), max_pages=10)

    results = [r for r in report["results"] if not r.get("derived")]
    assert len(results) == len(expected["results"])
    for want, got in zip(expected["results"], results):
        interval = want["reference_interval"] or {}
        assert got["test"] == want["test_name"].rstrip(".")
        assert got["value"] == want["value"]
        assert got["value_text"] == want["value_text"]
        assert got["unit"] == want["unit"]
        assert got["flag"] == (want["flag"] and want["flag"][0])
        assert got["ref_low"] == interval.get("lower")
        assert got["ref_high"] == interval.get("upper")

    assert report["patient"]["age"] == expected["patient"]["age"]
    assert report["patient"]["sex"] == expected["patient"]["sex"].lower()

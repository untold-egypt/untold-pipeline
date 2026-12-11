"""Fact-check gate, both directions. Run: python3 tests/test_factcheck.py

Needs network (it reads a real page). No API key: the model verdict is stubbed.
"""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from pipeline import script as S  # noqa: E402

URL = "https://en.wikipedia.org/wiki/Cleopatra"


class Stub:
    @staticmethod
    def text(*a, **k):
        return json.dumps({"supports": True, "note": "stub"}), None


def main():
    text, status = S.page_text(URL)
    assert text, "page not readable: %s" % status
    low = text.lower()
    i = low.find("was queen of the ptolemaic kingdom")
    assert i > 0, "page changed, pick another anchor sentence"
    verbatim = S._norm(text[i - 60:i + 150])

    cases = [
        (verbatim, True, "verbatim quote from the page"),
        (verbatim.replace("Queen", "ruler"), True, "one word swapped"),
        ("She" + verbatim[verbatim.find(" was Queen"):], True, "opening word changed"),
        ("Cleopatra personally designed the lighthouse of Alexandria", False, "paraphrase"),
        ("Cleopatra commissioned the Pharos and funded it herself in 40 BC", False, "fabrication"),
    ]
    bad = 0
    for quote, want_keep, label in cases:
        score = S.quote_score(quote, text)
        got = score >= 0.90
        print("%-22s %.2f  %s %s" % (label, score, "KEEP" if got else "DROP",
                                     "" if got == want_keep else "<-- WRONG"))
        bad += got != want_keep

    S.gemini = Stub()
    cfg = {"pipeline": {"allowed_source_domains": ["wikipedia.org"]}}
    sc = {"shots": [
        {"narration": "keep me", "claims": [{"statement": "queen 51-30 BC",
                                             "quote": verbatim, "source_url": URL}]},
        {"narration": "drop me", "claims": [{"statement": "built the lighthouse",
                                             "quote": "Cleopatra built the Pharos herself",
                                             "source_url": URL}]},
        {"narration": "drop me too", "claims": [{"statement": "no source",
                                                 "quote": "", "source_url": ""}]},
    ]}
    kept, report = S.factcheck(cfg, sc)
    print()
    print(report)
    ok = [s["narration"] for s in kept["shots"]] == ["keep me"]
    print("gate kept the right shot:", ok)
    print("FAILURES:", bad + (0 if ok else 1))
    return 1 if (bad or not ok) else 0


if __name__ == "__main__":
    sys.exit(main())

"""v3_cutoffs.json: each built part's cutoffs and settings, and the freeze_hash map that pins the request the eval runs.
Nothing here calls Jev: the request test replaces jev_client.ask_many with a stub that keeps what it was sent."""
import copy, json, os, re, sys
import pytest

CODE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(CODE, "scripts"))
CUTOFFS = os.path.join(CODE, "v3_cutoffs.json")


@pytest.fixture
def mods(monkeypatch):
    for v in ("JEV_SOURCES_SETUP", "JEV_SOURCES_JEV_REPLAY", "JEV_SOURCES_JEV_RECORDS"):
        monkeypatch.delenv(v, raising=False)
    for m in ("rerank", "jev_client", "setups"):
        sys.modules.pop(m, None)
    import jev_client, setups
    yield jev_client, setups
    for m in ("rerank", "jev_client", "setups"):
        sys.modules.pop(m, None)


def built_parts(jev_client, setups):
    """The parts this branch builds: the switches in setups.KNOWN that are parts (wide is a routing switch only)."""
    return [p for p in setups.KNOWN if p in jev_client.PART_MODULES]


def load():
    with open(CUTOFFS, encoding="utf-8") as f:
        return json.load(f)


def test_every_built_part_has_a_number_for_each_of_its_slots(mods):
    C, S = mods
    d = load()
    assert d["model"] == C.MODEL
    for p in built_parts(C, S):
        assert set(d["cutoffs"][p]) == set(C.CUTOFF_SLOTS[p]), p
        assert all(isinstance(v, (int, float)) for v in d["cutoffs"][p].values()), p
        assert set(d["fit_on"][p]) == set(C.CUTOFF_SLOTS[p]), p
        assert p in d["settings"], p


def test_question_freeze_hash(mods):
    """The request each built part sends today hashes to the value frozen after tuning, so the eval runs it."""
    C, S = mods
    d = load()
    if "freeze_hash" not in d:
        pytest.skip("v3_cutoffs.json has no freeze_hash map yet (the freeze step writes it)")
    for p in built_parts(C, S):
        assert p in d["freeze_hash"], f"{p} is built but has no freeze_hash entry"
        assert C.freeze_hash(p, d["settings"][p], d["cutoffs"][p]) == d["freeze_hash"][p], p


class Stub:
    """Stands in for jev_client.ask_many: keeps (state, questions) and answers every question 0.5."""
    def __init__(self):
        self.sent = []

    def __call__(self, state, questions, deadline_s, per_request=None, *, cutoff=None, **_):
        self.sent.append((state, questions))
        return {"answers": {q: {"type": "noul", "noul": 0.5} for q in questions},
                "usage": {"input_tokens": 1, "output_tokens": 1}, "request_id": "r1", "ms": 1, "attempts": 1,
                "calls": [{"questions": list(questions), "request_id": "r1"}]}


ROWS = [{"id": "docs/a#0", "heading": "Heading A", "text": "Text of A."},
        {"id": "docs/b#1", "heading": "Heading B", "text": "Text of B."}]


def _fill(template, row):
    """The template with each data field named `section` given the row's heading and text: a field whose value is the
    word "section" gets {"heading", "text"}; a question string ending in the word "section" gets them spliced in."""
    q = copy.deepcopy(template)
    ins = q["instructions"]
    if isinstance(ins, dict):
        for k, v in ins.items():
            if v == "section":
                ins[k] = {"heading": row["heading"], "text": row["text"]}
    elif ins.endswith("\n\nsection"):
        q["instructions"] = ins[:-len("section")] + row["heading"] + "\n" + row["text"]
    return q


def _expected(R, part, settings):
    tmpl = R.questions(part, settings)
    want = {}
    for name, t in tmpl.items():
        if "`section`" in json.dumps(t) or "section" in json.dumps(t.get("instructions")):
            for k, row in enumerate(ROWS):
                want[f"{name}_{k}"] = _fill(t, row)
        else:
            want[name] = t
    return want


def test_request_built_from_file_settings(mods, monkeypatch, tmp_path):
    C, S = mods
    d = load()
    asking = [p for p in built_parts(C, S) if p in S.JEV]
    assert asking, "no built part asks Jev at lookup"
    import rerank as R
    monkeypatch.setattr(R, "section_text", lambda s: {"heading": s["heading"], "text": s["text"]})
    secs = [dict(r, path=r["id"].split("#")[0] + ".md", kind="reference", tokens=5, depth="READ FULL", by="keyword")
            for r in ROWS]
    for part in asking:
        st = d["settings"][part]
        stub = Stub()
        monkeypatch.setattr(C, "ask_many", stub)
        monkeypatch.setattr(R, "CUTOFFS_PATH", CUTOFFS)
        R.score(part, "how do I retry a 429", "retry 429 backoff", secs)
        state, sent = stub.sent[-1]
        assert sent == _expected(R, part, st), part
        assert set(state) == set(R.state_keys(part, st)), part
        # the same lookup with another wording in a copy of the file sends other questions
        other = copy.deepcopy(d)
        other["settings"][part]["wording"] = 1 - st["wording"]
        f = tmp_path / f"{part}.json"
        f.write_text(json.dumps(other))
        monkeypatch.setattr(R, "CUTOFFS_PATH", str(f))
        R.score(part, "how do I retry a 429", "retry 429 backoff", secs)
        changed = stub.sent[-1][1]
        assert changed != sent and changed == _expected(R, part, other["settings"][part]), part

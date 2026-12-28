import json

import pytest
from test_assess import read

from linkgraph.config import Config
from linkgraph.errors import LinkGraphError
from linkgraph.store import Store
from linkgraph.suggest import assess, judge


@pytest.fixture
def store(tmp_path):
    opened = Store.open(tmp_path)
    yield opened
    opened.close()


@pytest.fixture
def asked(store):
    read(store, "https://e.com/docs/a", links=("https://e.com/docs/b", "https://e.com/docs/c"))
    return assess.assess(store, Config())


def judgement(asked, *ratings, decision="enough", missing=()):
    return {"assessment_id": asked["assessment_id"], "decision": decision,
            "missing": list(missing),
            "ratings": [{"suggestion_id": i, "rating": r, "reason": "why"} for i, r in ratings]}


def test_ratings_reorder_and_enough_changes_the_verdict(store, asked):
    first, second = [c["suggestion_id"] for c in asked["candidates"]]
    result = judge.apply(store, judge.parse(judgement(asked, (second, 5), (first, 1))))
    assert [r["suggestion_id"] for r in result["ranked"]] == [second, first]
    assert result["verdict"] == "enough"
    assert store.assessment(asked["assessment_id"])["verdict"] == "enough"
    assert {r["decision"] for r in store.suggestions(asked["assessment_id"])} == {"pending"}
    assert store.nodes("approved") == []


def test_suggest_more_names_what_is_missing(store, asked):
    first = asked["candidates"][0]["suggestion_id"]
    result = judge.apply(store, judge.parse(
        judgement(asked, (first, 3), decision="suggest_more", missing=["retries"])))
    assert result["verdict"] == "suggest" and result["missing"] == ["retries"]


@pytest.mark.parametrize("change,message", [
    ({"extra": 1}, "Unknown field"),
    ({"decision": "approve"}, "'decision'"),
    ({"assessment_id": "1"}, "'assessment_id'"),
    ({"assessment_id": True}, "'assessment_id'"),
    ({"assessment_id": 10**30}, "'assessment_id'"),
    ({"missing": ["x"] * 11}, "'missing'"),
    ({"missing": ["x" * 201]}, "'missing'"),
    ({"ratings": [{"suggestion_id": 1, "rating": 6, "reason": ""}]}, "Each rating"),
    ({"ratings": [{"suggestion_id": 1, "rating": 1, "reason": ""}] * 2}, "twice"),
    ({"decision": "suggest_more"}, "missing topic"),
    ({"decision": "suggest_more", "missing": ["x"]}, "3 or more"),
])
def test_bad_judgements_are_named(asked, change, message):
    with pytest.raises(LinkGraphError, match=message):
        judge.parse(judgement(asked) | change)


def test_unknown_suggestion_or_assessment_is_refused_and_nothing_stored(store, asked):
    with pytest.raises(LinkGraphError, match="no suggestion 999"):
        judge.apply(store, judge.parse(judgement(asked, (999, 4))))
    with pytest.raises(LinkGraphError, match="no assessment 999"):
        judge.apply(store, judge.parse(judgement(asked) | {"assessment_id": 999}))
    assert store.assessment(asked["assessment_id"])["judgement_json"] is None


@pytest.mark.parametrize("content", ["not json", "[1]", "[" * 100_000, " " * (judge.MAX_BYTES + 1)])
def test_hostile_files(tmp_path, content):
    path = tmp_path / "j.json"
    path.write_text(content)
    with pytest.raises(LinkGraphError):
        judge.read(path)


def test_folder_is_not_a_file(tmp_path):
    with pytest.raises(LinkGraphError):
        judge.read(tmp_path)


def test_good_file(tmp_path, asked):
    path = tmp_path / "j.json"
    path.write_text(json.dumps(judgement(asked)))
    assert judge.read(path)["decision"] == "enough"

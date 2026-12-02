import copy
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import app as app_module  # noqa: E402
import engine  # noqa: E402


@pytest.fixture()
def client():
    app_module.app.config.update(TESTING=True)
    return app_module.app.test_client()


@pytest.fixture()
def sample_state(client):
    res = client.get("/api/sample")
    assert res.status_code == 200
    return res.get_json()["state"]


def solve(client, state):
    return client.post("/api/solve", json=state)


def test_index_and_health(client):
    page = client.get("/")
    assert page.status_code == 200
    assert "StudioGuard".encode() in page.data
    assert client.get("/healthz").get_json() == {"ok": True}
    assert client.get("/api/meta").get_json()["max_lines"] == 12


def test_solve_returns_minimum_plan_and_verification(client, sample_state):
    res = solve(client, sample_state)
    assert res.status_code == 200
    body = res.get_json()
    assert body["solution"]["feasible"] is True
    assert body["solution"]["cut"] == ["L3", "L4", "L5", "L9", "L10", "L12"]
    assert all(row["ok"] for row in body["verification"])
    assert {p["id"] for p in body["plan"]} == set(body["solution"]["cut"])


def test_trial_close_rejected_rolls_back(client, sample_state):
    # Singer needs Kick; L2 is its only Kick line.  Closing it must be refused
    # and the wiring preserved.
    res = client.post("/api/trial-close", json={**sample_state, "line_id": "L2"})
    assert res.status_code == 409
    body = res.get_json()
    assert body["accepted"] is False
    returned = {ln["id"]: ln for ln in body["state"]["lines"]}
    assert returned["L2"]["closed"] is False
    # Names must be untouched as well.
    before = {hp["id"]: hp for hp in sample_state["headphones"]}
    after = {hp["id"]: hp for hp in body["state"]["headphones"]}
    assert before == after
    assert body["solution"]["feasible"] is True


def test_trial_close_accepted_recomputes_on_remaining_lines(client, sample_state):
    # L3 (GTR -> Singer) leaks; closing it early is still solvable.
    res = client.post("/api/trial-close", json={**sample_state, "line_id": "L3"})
    assert res.status_code == 200
    body = res.get_json()
    assert body["accepted"] is True
    assert body["open_count"] == 11
    line = {ln["id"]: ln for ln in body["state"]["lines"]}["L3"]
    assert line["closed"] is True
    # Remaining/cut only cover lines that are still open.
    assert "L3" not in body["solution"]["remaining"]
    assert "L3" not in body["solution"]["cut"]
    assert all(row["ok"] for row in body["verification"])


def test_trial_close_locked_line_is_refused(client, sample_state):
    res = client.post("/api/trial-close", json={**sample_state, "line_id": "L1"})
    assert res.status_code == 409
    assert res.get_json()["accepted"] is False
    assert res.get_json()["state"]["lines"][0]["locked"] is True


def test_trial_close_unknown_line(client, sample_state):
    res = client.post("/api/trial-close", json={**sample_state, "line_id": "L99"})
    assert res.status_code == 400
    assert "L99" in res.get_json()["error"]


def test_update_rules_rejected_rolls_back_names(client, sample_state):
    # Make Singer forbid Vocal, which is locked (L1) - impossible isolation.
    res = client.post("/api/update-rules", json={
        **sample_state, "headphone_id": "Singer",
        "must": ["Kick"], "forbid": ["GTR", "Click", "Vocal"],
    })
    assert res.status_code == 409
    body = res.get_json()
    assert body["accepted"] is False
    returned = {hp["id"]: hp for hp in body["state"]["headphones"]}
    # Original lists returned untouched.
    assert returned["Singer"]["must"] == ["Vocal", "Kick"]
    assert returned["Singer"]["forbid"] == ["GTR", "Click"]
    assert "退回原来的名单" in body["reason"]


def test_update_rules_accepted_when_still_isolatable(client, sample_state):
    # Guitarist no longer forbids Vocal -> fewer cuts needed?  Actually it
    # still needs GTR only; dropping the Vocal/Click bans is feasible.
    res = client.post("/api/update-rules", json={
        **sample_state, "headphone_id": "Guitarist",
        "must": ["GTR"], "forbid": [],
    })
    assert res.status_code == 200
    body = res.get_json()
    assert body["accepted"] is True
    hp = {h["id"]: h for h in body["state"]["headphones"]}["Guitarist"]
    assert hp == {"id": "Guitarist", "must": ["GTR"], "forbid": []}
    assert "L9" not in body["solution"]["cut"]  # Vocal -> Guitarist kept
    assert "L10" not in body["solution"]["cut"]  # Click -> Guitarist kept


def test_update_rules_invalid_overlap_is_rejected(client, sample_state):
    res = client.post("/api/update-rules", json={
        **sample_state, "headphone_id": "Bassist",
        "must": ["Click"], "forbid": ["Click"],
    })
    assert res.status_code == 400

    # ...and the page state is unchanged afterwards.
    after = client.post("/api/solve", json=sample_state).get_json()
    bass = {h["id"]: h for h in after["state"]["headphones"]}["Bassist"]
    assert bass["must"] == ["Bass"] and bass["forbid"] == ["Click"]


def test_solve_rejects_bad_payload(client, sample_state):
    bad = copy.deepcopy(sample_state)
    bad["lines"][-1]["id"] = bad["lines"][0]["id"]
    res = solve(client, bad)
    assert res.status_code == 400
    assert "线路编号重复" in res.get_json()["error"]

    too_many = copy.deepcopy(sample_state)
    too_many["lines"] = [
        {"id": f"X{i}", "source": f"S{i}", "targets": ["Singer"]}
        for i in range(13)
    ]
    res = solve(client, too_many)
    assert res.status_code == 400
    assert "12" in res.get_json()["error"]


def test_round_trip_state_shape():
    state = engine.parse_state(app_module.SAMPLE)
    dumped = app_module._serialize_state(state)
    again = engine.parse_state(dumped)
    assert dumped == app_module._serialize_state(again)

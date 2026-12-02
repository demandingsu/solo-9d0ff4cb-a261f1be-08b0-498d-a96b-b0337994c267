import itertools
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import engine  # noqa: E402


def net(lines, headphones):
    return engine.parse_state({"lines": lines, "headphones": headphones})


def brute_force_min_cut(state):
    """Independent exhaustive check of the minimum number of cuttable lines."""
    network = state.open_network()
    cuttable = [ln for ln in network.lines if not ln.locked]
    best = None
    for size in range(len(cuttable) + 1):
        for subset in itertools.combinations(cuttable, size):
            cut = {ln.id for ln in subset}
            keep = [ln.id for ln in network.lines if ln.id not in cut]
            rows = engine.verify(network, keep)
            if all(row["ok"] for row in rows):
                return size
    return best


def test_sample_minimum_cut_is_exact():
    state = net(
        [
            {"id": "L1", "source": "Vocal", "targets": ["Singer"], "locked": True},
            {"id": "L2", "source": "Kick", "targets": ["Singer"]},
            {"id": "L3", "source": "GTR", "targets": ["Singer"]},
            {"id": "L4", "source": "Click", "targets": ["Singer"]},
            {"id": "L5", "source": "Vocal", "targets": ["Drummer"]},
            {"id": "L6", "source": "Click", "targets": ["Drummer"], "locked": True},
            {"id": "L7", "source": "Bass", "targets": ["Drummer"]},
            {"id": "L8", "source": "GTR", "targets": ["Guitarist"]},
            {"id": "L9", "source": "Vocal", "targets": ["Guitarist"]},
            {"id": "L10", "source": "Click", "targets": ["Guitarist"]},
            {"id": "L11", "source": "Bass", "targets": ["Bassist"]},
            {"id": "L12", "source": "Click", "targets": ["Bassist"]},
        ],
        [
            {"id": "Singer", "must": ["Vocal", "Kick"], "forbid": ["GTR", "Click"]},
            {"id": "Drummer", "must": ["Click", "Bass"], "forbid": ["Vocal"]},
            {"id": "Guitarist", "must": ["GTR"], "forbid": ["Vocal", "Click"]},
            {"id": "Bassist", "must": ["Bass"], "forbid": ["Click"]},
        ],
    )
    solution = engine.solve(state.open_network())
    assert solution.feasible
    assert solution.cut == ["L3", "L4", "L5", "L9", "L10", "L12"]
    assert len(solution.cut) == brute_force_min_cut(state)
    assert not set(solution.cut) & {"L1", "L6"}  # locked lines never cut
    for row in engine.verify(state.open_network(), solution.remaining):
        assert row["ok"], row


def test_parallel_sends_all_cut():
    # Two parallel A sends reach H1; both must go to isolate it.
    state = net(
        [
            {"id": "L1", "source": "A", "targets": ["H1"]},
            {"id": "L2", "source": "A", "targets": ["H1"]},
            {"id": "L3", "source": "B", "targets": ["H1"]},
        ],
        [{"id": "H1", "must": ["B"], "forbid": ["A"]}],
    )
    solution = engine.solve(state.open_network())
    assert solution.feasible
    assert solution.cut == ["L1", "L2"]
    assert solution.remaining == ["L3"]
    assert len(solution.cut) == brute_force_min_cut(state)


def test_shared_send_kept_when_all_targets_need_it():
    # One line feeds Kick to two packs, both must hear it.
    state = net(
        [{"id": "L1", "source": "Kick", "targets": ["H1", "H2"]}],
        [
            {"id": "H1", "must": ["Kick"], "forbid": []},
            {"id": "H2", "must": ["Kick"], "forbid": []},
        ],
    )
    solution = engine.solve(state.open_network())
    assert solution.feasible and solution.cut == []


def test_leaking_shared_send_is_forced_cut_then_must_fails():
    # L1 leaks Kick into H2 but is H1's only Kick feed.
    state = net(
        [{"id": "L1", "source": "Kick", "targets": ["H1", "H2"]}],
        [
            {"id": "H1", "must": ["Kick"], "forbid": []},
            {"id": "H2", "must": [], "forbid": ["Kick"]},
        ],
    )
    solution = engine.solve(state.open_network())
    assert not solution.feasible
    assert any("H1" in f and "Kick" in f for f in solution.failures)


def test_no_cut_needed():
    state = net(
        [{"id": "L1", "source": "A", "targets": ["H1"], "locked": True}],
        [{"id": "H1", "must": ["A"], "forbid": []}],
    )
    solution = engine.solve(state.open_network())
    assert solution.feasible and solution.cut == []
    assert solution.remaining == ["L1"]


def test_locked_forbidden_line_is_infeasible():
    state = net(
        [{"id": "L1", "source": "A", "targets": ["H1"], "locked": True}],
        [{"id": "H1", "must": [], "forbid": ["A"]}],
    )
    solution = engine.solve(state.open_network())
    assert not solution.feasible
    assert "L1" in solution.reason and "不能关" in solution.reason
    assert solution.cut == []


def test_must_and_forbid_overlap_is_rejected_by_validation():
    with pytest.raises(engine.ValidationError):
        net(
            [{"id": "L1", "source": "A", "targets": ["H1"]}],
            [{"id": "H1", "must": ["A"], "forbid": ["A"]}],
        )


def test_closed_line_is_not_a_route():
    state = net(
        [
            {"id": "L1", "source": "A", "targets": ["H1"]},
            {"id": "L2", "source": "B", "targets": ["H1"], "closed": True},
        ],
        [{"id": "H1", "must": ["A", "B"], "forbid": []}],
    )
    solution = engine.solve(state.open_network())
    assert not solution.feasible
    assert any("H1" in f and "B" in f for f in solution.failures)


def test_must_mic_unreachable_after_cut_report():
    state = net(
        [
            {"id": "L1", "source": "A", "targets": ["H1", "H2"]},
            {"id": "L2", "source": "A", "targets": ["H2"]},
        ],
        [
            {"id": "H1", "must": ["A"], "forbid": []},
            {"id": "H2", "must": [], "forbid": ["A"]},
        ],
    )
    # Both A lines must go to keep A out of H2, which strips H1's must mic.
    solution = engine.solve(state.open_network())
    assert not solution.feasible
    assert any("H1" in f and "A" in f for f in solution.failures)


def test_validation_limits_and_duplicates():
    lines = [
        {"id": f"L{i}", "source": f"M{i}", "targets": ["H"]}
        for i in range(1, 14)
    ]
    with pytest.raises(engine.ValidationError):
        net(lines, [{"id": "H", "must": [], "forbid": []}])

    with pytest.raises(engine.ValidationError):
        net(
            [
                {"id": "L1", "source": "A", "targets": ["H"]},
                {"id": "L1", "source": "B", "targets": ["H"]},
            ],
            [{"id": "H", "must": [], "forbid": []}],
        )

    # Parallel sends from the same mic are allowed (two physical sends).
    state = net(
        [
            {"id": "L1", "source": "A", "targets": ["H"]},
            {"id": "L2", "source": "A", "targets": ["H"]},
        ],
        [{"id": "H", "must": ["A"], "forbid": []}],
    )
    assert len(state.lines) == 2

    with pytest.raises(engine.ValidationError):
        net(
            [{"id": "L1", "source": "A", "targets": ["Nope"]}],
            [{"id": "H", "must": [], "forbid": []}],
        )

    with pytest.raises(engine.ValidationError):
        net(
            [{"id": "L1", "source": "A", "targets": ["H"]}],
            [{"id": "H", "must": ["A"], "forbid": ["A"]}],
        )


def test_single_send_can_feed_two_packs():
    state = net(
        [{"id": "L1", "source": "Click", "targets": ["Drummer", "Bassist"]}],
        [
            {"id": "Drummer", "must": ["Click"], "forbid": []},
            {"id": "Bassist", "must": ["Click"], "forbid": []},
        ],
    )
    solution = engine.solve(state.open_network())
    assert solution.feasible and solution.cut == []


def test_twelve_line_ceiling_still_exact():
    lines = [{"id": f"L{i}", "source": f"M{i}", "targets": ["H"]}
             for i in range(1, 13)]
    state = net(lines, [{"id": "H", "must": ["M12"],
                         "forbid": [f"M{i}" for i in range(1, 12)]}])
    solution = engine.solve(state.open_network())
    assert solution.feasible
    assert len(solution.cut) == 11
    assert "L12" in solution.remaining
    assert len(solution.cut) == brute_force_min_cut(state)

"""StudioGuard — microphone/return crosstalk isolation drill page."""
from __future__ import annotations

import os

from flask import Flask, jsonify, render_template, request

import engine

app = Flask(__name__)


def _serialize_state(state: engine.State) -> dict:
    return {
        "mics": list(state.mics),
        "headphones": [
            {"id": hp.id, "must": list(hp.must), "forbid": list(hp.forbid)}
            for hp in state.headphones.values()
        ],
        "lines": [
            {"id": ln.id, "source": ln.source, "targets": list(ln.targets),
             "locked": ln.locked, "closed": ln.closed}
            for ln in state.lines
        ],
    }


def _plan(network: engine.Network, solution: engine.Solution) -> list[dict]:
    by_id = {ln.id: ln for ln in network.lines}
    plan = []
    for lid in solution.cut:
        ln = by_id[lid]
        plan.append({
            "id": ln.id,
            "source": ln.source,
            "targets": list(ln.targets),
            "text": f"{ln.id}：{ln.source} → {'、'.join(ln.targets)}",
        })
    return plan


def _response(state: engine.State, accepted: bool, reason: str = "",
              http_status: int = 200):
    network = state.open_network()
    solution = engine.solve(network)
    body = {
        "ok": True,
        "accepted": accepted,
        "reason": reason,
        "state": _serialize_state(state),
        "solution": solution.as_dict(),
        "plan": _plan(network, solution) if solution.feasible else [],
        "verification": (engine.verify(network, solution.remaining)
                         if solution.feasible else []),
        "open_count": len(network.lines),
        "max_lines": engine.MAX_LINES,
    }
    return jsonify(body), http_status


def _bad(message: str):
    return jsonify({"ok": False, "error": message}), 400


def _parse(body):
    try:
        return engine.parse_state(body), None
    except engine.ValidationError as exc:
        return None, _bad(str(exc))


@app.get("/")
def index():
    return render_template("index.html", max_lines=engine.MAX_LINES)


@app.get("/api/meta")
def meta():
    return jsonify({"max_lines": engine.MAX_LINES})


@app.get("/api/sample")
def sample():
    """The built-in demo wiring, so the page can load a realistic drill."""
    state = engine.parse_state(SAMPLE)
    return jsonify({"ok": True, "state": _serialize_state(state)})


@app.post("/api/solve")
def solve_endpoint():
    body = request.get_json(silent=True)
    state, error = _parse(body)
    if error:
        return error
    return _response(state, accepted=True)


@app.post("/api/trial-close")
def trial_close():
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return _bad("请求体必须是 JSON 对象")
    line_id = engine.clean_name(body.get("line_id"))
    state, error = _parse(body)
    if error:
        return error

    line = next((ln for ln in state.lines if ln.id == line_id), None)
    if line is None:
        return _bad(f"没有找到线路「{line_id}」")
    if line.closed:
        return _response(state, accepted=False, http_status=409,
                         reason=f"线路 {line_id} 已经关掉了，无需再关。")
    if line.locked:
        return _response(state, accepted=False, http_status=409,
                         reason=f"线路 {line_id} 标记为不能关，不能试关。")

    # Candidate wiring: this line closed.  Only accept when isolation on the
    # remaining open lines is still possible; otherwise keep the old wiring.
    candidate = engine.State(
        mics=list(state.mics),
        headphones=state.headphones,
        lines=[engine.Line(id=ln.id, source=ln.source, targets=ln.targets,
                           locked=ln.locked,
                           closed=True if ln.id == line_id else ln.closed)
               for ln in state.lines],
    )
    solution = engine.solve(candidate.open_network())
    if not solution.feasible:
        return _response(
            state, accepted=False, http_status=409,
            reason=(f"试关 {line_id} 后无法完成隔离，已退回原来的接法。"
                    + solution.reason))
    return _response(
        candidate, accepted=True,
        reason=f"已受理：线路 {line_id} 已关闭，按剩余线路重算了隔离方案。")


@app.post("/api/update-rules")
def update_rules():
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return _bad("请求体必须是 JSON 对象")
    hp_id = engine.clean_name(body.get("headphone_id"))
    must = body.get("must")
    forbid = body.get("forbid")
    if not isinstance(must, list) or not isinstance(forbid, list):
        return _bad("must 与 forbid 必须是数组")
    state, error = _parse(body)
    if error:
        return error
    if hp_id not in state.headphones:
        return _bad(f"没有找到耳机「{hp_id}」")

    # Build the edited state and re-validate it as a whole (this catches
    # must/forbid overlaps, blank names, and so on).
    headphones = {
        hid: engine.Headphone(
            id=hp.id,
            must=list(must) if hid == hp_id else list(hp.must),
            forbid=list(forbid) if hid == hp_id else list(hp.forbid),
        )
        for hid, hp in state.headphones.items()
    }
    candidate = engine.State(
        mics=list(state.mics), headphones=headphones, lines=list(state.lines))
    try:
        candidate = engine.parse_state(_serialize_state(candidate))
    except engine.ValidationError as exc:
        return _bad(str(exc))

    solution = engine.solve(candidate.open_network())
    if not solution.feasible:
        return _response(
            state, accepted=False, http_status=409,
            reason=(f"耳机「{hp_id}」的名单这样改后无法完成隔离，"
                    "已退回原来的名单。" + solution.reason))
    return _response(
        candidate, accepted=True,
        reason=(f"已受理：耳机「{hp_id}」的必听/禁听名单已更新，"
                "按剩余线路重算了隔离方案。"))


@app.get("/healthz")
def healthz():
    return jsonify({"ok": True})


SAMPLE = {
    "lines": [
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
    "headphones": [
        {"id": "Singer", "must": ["Vocal", "Kick"], "forbid": ["GTR", "Click"]},
        {"id": "Drummer", "must": ["Click", "Bass"], "forbid": ["Vocal"]},
        {"id": "Guitarist", "must": ["GTR"], "forbid": ["Vocal", "Click"]},
        {"id": "Bassist", "must": ["Bass"], "forbid": ["Click"]},
    ],
}


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", "8000")))

"""Crosstalk-isolation solver for a studio cue/return network.

Model
-----
* A *mic* (话筒) is a source that can bleed into cue feeds.
* A *line* (送声线路) is a directed send entered as currently open:
  ``mic -> one or more headphones`` (a shared cue send may feed several
  packs through the same line).  A line can be marked ``locked``
  (不能关): a locked line is never cut.  A line can also be recorded as
  already ``closed`` during a drill.
* A *headphone* (耳机) has two mic lists:
    - ``must``   (必听): every mic here must reach this headphone through at
      least one still-open line;
    - ``forbid`` (禁听): no still-open line from such a mic may reach this
      headphone.

Goal: cut as few lines as possible so every headphone hears all of its must
mics and none of its forbidden mics.  If that is impossible, say why.

Solver
------
A line can leak only if its source is forbidden at one of its targets, so
only leaking lines are ever worth cutting; cutting any other line can only
hurt must rules.  The solver enumerates cut-sets of leaking lines by
increasing size (at most 12 recorded lines, i.e. at most 4096 subsets) and
returns the first feasible one.  Because candidates are shared between
headphones, this is a genuine optimisation: one line may be required by one
pack and forbidden by another.

Infeasibility arises when:
* a locked line carries a forbidden mic to one of its targets, or
* a must mic has no surviving line to its headphone, e.g. after a manual
  trial cut or because no such line was entered.

The 12-line cap applies to all recorded sends (open or closed), matching the
drill brief while keeping the search bounded.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from itertools import combinations


MAX_LINES = 12        # hard cap on recorded send lines (open or closed)


class ValidationError(ValueError):
    """Raised when a submitted network description is not well formed."""


@dataclass(frozen=True)
class Line:
    id: str
    source: str            # mic id
    targets: tuple[str, ...]  # headphone ids
    locked: bool = False
    closed: bool = False


@dataclass
class Headphone:
    id: str
    must: list[str] = field(default_factory=list)
    forbid: list[str] = field(default_factory=list)


@dataclass
class Network:
    mics: list[str]
    headphones: dict[str, Headphone]
    lines: list[Line]


@dataclass
class State:
    """Operator-visible drill state, including the closed-line history."""
    mics: list[str]
    headphones: dict[str, Headphone]
    lines: list[Line]

    def open_network(self) -> Network:
        return Network(
            mics=list(self.mics),
            headphones=self.headphones,
            lines=[ln for ln in self.lines if not ln.closed],
        )


@dataclass
class Solution:
    feasible: bool
    cut: list[str] = field(default_factory=list)
    remaining: list[str] = field(default_factory=list)
    reason: str = ""
    failures: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {
            "feasible": self.feasible,
            "cut": self.cut,
            "remaining": self.remaining,
            "reason": self.reason,
            "failures": self.failures,
        }


def clean_name(text) -> str:
    """Collapse whitespace around and inside a name."""
    return " ".join(str(text if text is not None else "").split()).strip()


def _clean_mic_list(value, label: str) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list):
        raise ValidationError(f"{label}名单必须是数组")
    out: list[str] = []
    for item in value:
        if not isinstance(item, str):
            raise ValidationError(f"{label}名单含有非文本名称")
        name = clean_name(item)
        if not name:
            raise ValidationError(f"{label}名单含有空名称")
        if name not in out:
            out.append(name)
    return out


def _clean_targets(value, line_id: str) -> tuple[str, ...]:
    """Accept a target name, a comma-separated string, or a list of names."""
    if isinstance(value, str):
        raw_items = value.split(",")
    elif isinstance(value, list):
        raw_items = value
    else:
        raw_items = []
    out: list[str] = []
    for item in raw_items:
        if not isinstance(item, str):
            raise ValidationError(f"线路 {line_id} 的目标耳机必须使用文本名称")
        name = clean_name(item)
        if not name:
            continue
        if name not in out:
            out.append(name)
    if not out:
        raise ValidationError(f"线路 {line_id} 缺少接收耳机")
    return tuple(out)


def parse_state(payload) -> State:
    """Validate a full drill state (including closed lines) from JSON.

    Shape::

        {"lines": [{"id": "L1", "source": "Vocal", "targets": ["Singer"],
                    "locked": true, "closed": false}, ...],
         "headphones": [{"id": "Singer", "must": ["Vocal"],
                         "forbid": ["GTR"]}, ...]}

    ``targets`` may also be given as a single comma-separated string.
    """
    if not isinstance(payload, dict):
        raise ValidationError("请求体必须是 JSON 对象")

    raw_lines = payload.get("lines")
    raw_hps = payload.get("headphones")
    if not isinstance(raw_lines, list):
        raise ValidationError("lines 必须是数组")
    if not isinstance(raw_hps, list):
        raise ValidationError("headphones 必须是数组")
    if not raw_hps:
        raise ValidationError("至少需要登记一个耳机")
    if len(raw_lines) > MAX_LINES:
        raise ValidationError(
            f"最多只能录入 {MAX_LINES} 条线路，当前 {len(raw_lines)} 条")

    mic_order: list[str] = []

    def add_mic(name: str) -> None:
        if name not in mic_order:
            mic_order.append(name)

    headphones: dict[str, Headphone] = {}
    for i, raw in enumerate(raw_hps):
        if not isinstance(raw, dict):
            raise ValidationError(f"第 {i + 1} 个耳机格式错误")
        hid = clean_name(raw.get("id"))
        if not hid:
            raise ValidationError(f"第 {i + 1} 个耳机缺少名称")
        if hid in headphones:
            raise ValidationError(f"耳机名称重复：{hid}")
        must = _clean_mic_list(raw.get("must"), f"耳机「{hid}」必听")
        forbid = _clean_mic_list(raw.get("forbid"), f"耳机「{hid}」禁听")
        overlap = [m for m in must if m in forbid]
        if overlap:
            raise ValidationError(
                f"耳机「{hid}」的必听与禁听名单冲突：{'、'.join(overlap)}")
        for m in must + forbid:
            add_mic(m)
        headphones[hid] = Headphone(id=hid, must=must, forbid=forbid)

    lines: list[Line] = []
    seen_ids: set[str] = set()
    for i, raw in enumerate(raw_lines):
        if not isinstance(raw, dict):
            raise ValidationError(f"第 {i + 1} 条线路格式错误")
        lid = clean_name(raw.get("id")) or f"L{i + 1}"
        src = clean_name(raw.get("source"))
        if not src:
            raise ValidationError(f"线路 {lid} 缺少送声话筒")
        if lid in seen_ids:
            raise ValidationError(f"线路编号重复：{lid}")
        targets = _clean_targets(
            raw.get("targets", raw.get("target")), lid)
        for tgt in targets:
            if tgt not in headphones:
                raise ValidationError(
                    f"线路 {lid} 指向未登记的耳机「{tgt}」，请先添加该耳机")
        locked = bool(raw.get("locked", False))
        closed = bool(raw.get("closed", False))
        if locked and closed:
            raise ValidationError(f"线路 {lid} 已标记不能关，不能是已关状态")
        seen_ids.add(lid)
        add_mic(src)
        lines.append(Line(id=lid, source=src, targets=targets,
                          locked=locked, closed=closed))

    return State(mics=mic_order, headphones=headphones, lines=lines)


# ---------------------------------------------------------------------------
# Solving and verification
# ---------------------------------------------------------------------------

def _audit(network: Network, surviving_ids) -> list[dict]:
    """Per-headphone audit of a surviving line set."""
    surviving = set(surviving_ids)
    arriving: dict[str, list[Line]] = {hid: [] for hid in network.headphones}
    for ln in network.lines:
        if ln.id not in surviving:
            continue
        for tgt in ln.targets:
            if tgt in arriving:
                arriving[tgt].append(ln)
    rows: list[dict] = []
    for hid, hp in network.headphones.items():
        lines = arriving.get(hid, [])
        heard: list[str] = []
        for ln in lines:
            if ln.source not in heard:
                heard.append(ln.source)
        missing = [m for m in hp.must if m not in heard]
        leaking = [ln.id for ln in lines if ln.source in hp.forbid]
        rows.append({
            "id": hid,
            "must": list(hp.must),
            "forbid": list(hp.forbid),
            "heard": heard,
            "missing": missing,
            "leaking": leaking,
            "ok": not missing and not leaking,
        })
    return rows


def verify(network: Network, remaining_ids) -> list[dict]:
    """Public helper: audit a proposed surviving set."""
    return _audit(network, remaining_ids)


def solve(network: Network) -> Solution:
    """Return the minimum-cut isolation plan (exact, deterministic)."""
    lines = network.lines
    order = {ln.id: i for i, ln in enumerate(lines)}

    def leaks(ln: Line) -> bool:
        return any(ln.source in network.headphones[t].forbid
                   for t in ln.targets)

    locked_leaks = [ln for ln in lines if ln.locked and leaks(ln)]
    if locked_leaks:
        failures = []
        for ln in locked_leaks:
            for tgt in ln.targets:
                if ln.source in network.headphones[tgt].forbid:
                    failures.append(
                        f"线路 {ln.id}（{ln.source} → {tgt}）不能关，"
                        f"但「{ln.source}」在耳机「{tgt}」的禁听名单里")
        return Solution(
            feasible=False,
            remaining=[ln.id for ln in lines],
            reason="无法完成隔离：" + "；".join(failures) + "。",
            failures=failures,
        )

    candidates = [ln for ln in lines if leaks(ln)]
    candidates.sort(key=lambda ln: order[ln.id])

    def rows_for(cut_ids: frozenset[str]) -> list[dict]:
        keep = [ln.id for ln in lines if ln.id not in cut_ids]
        return _audit(network, keep)

    def feasible(cut_ids: frozenset[str]) -> bool:
        return all(row["ok"] for row in rows_for(cut_ids))

    # Increasing cut-set size: the first feasible set is a minimum cut.
    for size in range(len(candidates) + 1):
        for subset in combinations(candidates, size):
            cut_ids = frozenset(ln.id for ln in subset)
            if feasible(cut_ids):
                cut = [ln.id for ln in candidates if ln.id in cut_ids]
                return Solution(
                    feasible=True,
                    cut=cut,
                    remaining=[ln.id for ln in lines
                               if ln.id not in cut_ids],
                )

    # No cut works: certify with the rules that fail even after cutting every
    # leaking line (no locked leak exists here, so leaks are always cuttable).
    all_cut = frozenset(ln.id for ln in candidates)
    failures: list[str] = []
    for row in rows_for(all_cut):
        for mic in row["missing"]:
            failures.append(
                f"耳机「{row['id']}」再没有线路能送必听话筒「{mic}」")
        if row["leaking"]:
            failures.append(
                f"耳机「{row['id']}」仍有线路无法切断："
                f"{'、'.join(row['leaking'])}")
    failures = list(dict.fromkeys(failures))
    if not failures:
        failures = ["没有可关的线路能消除全部串音"]
    return Solution(
        feasible=False,
        remaining=[ln.id for ln in lines],
        reason="无法完成隔离：" + "；".join(failures) + "。",
        failures=failures,
    )

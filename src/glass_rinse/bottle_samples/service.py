from dataclasses import dataclass, replace
from collections import defaultdict

from ..settings import SPEC
from ..failure_bayes.service import predict
from .allocation import choose, group


@dataclass(frozen=True)
class Candidate:
    ticket: str
    group: str
    zone: str
    value: float
    raw: tuple[float, ...]
    score: float
    requested: int
    route: str
    held: str | None
    novelty: str | None
    limit: float | None = None

    @property
    def eligible(self):
        return not self.held and self.requested > 0


def wanted(row, result, limit, slack):
    from .business import evaluate
    normalized = tuple((value - low) / (high - low)
                       for value, (low, high) in zip(row.readings, SPEC['ranges']))
    score, requested, route, held = evaluate(row, normalized, result.value, limit, slack or 0)
    if result.novelty and not held:
        held = result.novelty
    return Candidate(row.ticket, row.group, row.zone, result.value, row.readings,
                     round(score, 6), int(requested), route, held, result.novelty, float(limit))


def assemble(rows, model, capacity, limit, slack, reservation=None):
    """生成排台。reservation 为交班封账裁定“继续占用”的预留单位。

    预留单位在常规分配前锁定，只对证据仍有效、风险仍达阈值的同号
    单据生效；其余额度按现有规则重新竞争，避免无条件优先挤占新班
    风险资源。
    """
    reservation = dict(reservation or {})
    candidates = [wanted(row, predict(model, row), limit, slack) for row in rows]
    notes = {}
    if SPEC['code'] in {'2007', '2009'}:
        grouped = group(candidates, 'group')
        for row in candidates:
            members = grouped[row.group]
            if len(members) != 2 or any(member.held for member in members):
                notes[row.ticket] = '同组证据不完整或仍有异常'
        candidates = [replace(row, held=row.held or notes.get(row.ticket)) for row in candidates]
    reserved = {}
    by_ticket = {row.ticket: row for row in candidates}
    for ticket, qty in sorted(reservation.items()):
        row = by_ticket.get(ticket)
        if row is None or not row.eligible or qty <= 0:
            continue
        qty = min(qty, row.requested)
        if sum(reserved.values()) + qty <= capacity:
            reserved[ticket] = qty
    dropped = set(reservation) - set(reserved)
    if dropped:
        raise RuntimeError(f'接班预留无法在本班额度内锁定: {sorted(dropped)}')
    remaining_capacity = capacity - sum(reserved.values())
    decision = choose([row for row in candidates if row.ticket not in reserved], remaining_capacity)
    if isinstance(decision, tuple):
        approved, notes = decision
    else:
        approved = decision
    approved.update(reserved)
    overhead = 2 * len({row.group for row in candidates if approved.get(row.ticket)}) if SPEC['code'] == '2013' else 0
    if any(qty < 0 for qty in approved.values()) or sum(approved.values()) + overhead > capacity:
        raise RuntimeError('计划超出本班额度')
    output = []
    for row in sorted(candidates, key=lambda item: (-item.score, item.ticket)):
        qty = approved.get(row.ticket, 0)
        if qty and (not row.eligible or qty > row.requested):
            raise RuntimeError('业务规则发出了无效资源')
        status = '已分流' if notes.get(row.ticket) and not row.held and not qty else '复核' if row.held else ('已安排' if qty else ('等候' if row.requested else '观察'))
        reason = row.held or notes.get(row.ticket) or (row.route if qty else ('能力不足或组合约束未满足' if row.requested else '当前无需调度'))
        carried = row.ticket in reserved
        if carried:
            reason = '上一班未完成且风险仍达阈值，接班继续占用 · ' + reason
        output.append({'ticket': row.ticket, 'zone': row.zone, 'group': row.group, 'status': status,
                       'prediction': row.value, 'score': row.score, 'requested': row.requested,
                       'units': qty, 'reason': reason, 'readings': list(row.raw), 'route': row.route,
                       'carried': carried})
    return output

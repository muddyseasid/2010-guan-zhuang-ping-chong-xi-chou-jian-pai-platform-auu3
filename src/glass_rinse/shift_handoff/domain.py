"""执行回填与交班封账的纯领域规则。

规则要点：
- 只允许回填已签发票据上的单位，重复回填（同一幂等键）不新增实做数；
- 同一单据累计实做不得超过签发安排；
- 晚于截点的观测或修订不进入本班；
- 上一班未做完的安排按“证据是否仍有效、风险是否仍达阈值”
  决定继续占用、退回复核或释放，不直接清零也不无条件优先。
"""
from dataclasses import dataclass, field


class BackfillError(ValueError):
    """回填不满足业务约束。"""


class HandoffError(RuntimeError):
    """交班封账无法成立（如凭证已被其他交接更新）。"""


@dataclass(frozen=True)
class BackfillEntry:
    ticket: str
    units: int
    observed: str
    operator: str
    idem: str
    created: str


@dataclass(frozen=True)
class TicketExecution:
    ticket: str
    group: str
    zone: str
    issued: int
    done: int

    @property
    def remaining(self):
        return self.issued - self.done


@dataclass(frozen=True)
class CarryDecision:
    ticket: str
    group: str
    zone: str
    remaining: int
    action: str          # continue 继续占用 / review 退回复核 / release 释放
    reason: str
    prediction: float | None = None
    score: float | None = None
    novelty: str | None = None
    requested: int = 0


@dataclass
class ExecutionSummary:
    receipt_fingerprint: str
    cutoff: str
    issued_units: int
    done_units: int
    by_ticket: dict = field(default_factory=dict)

    @property
    def remaining_units(self):
        return self.issued_units - self.done_units

    @property
    def sealed(self):
        return self.remaining_units == 0


def validate_backfill(ticket, units, observed, cutoff, issued_map):
    """校验一次回填请求；返回规整后的单位数与观测时点。"""
    if not isinstance(ticket, str) or not ticket.strip() or len(ticket.strip()) > 60:
        raise BackfillError('回填单据号无效')
    ticket = ticket.strip()
    if ticket not in issued_map:
        raise BackfillError('只允许回填已签发的单位')
    if type(units) is not int or units <= 0:
        raise BackfillError('回填实做数须为正整数')
    point = observed
    if point is not None and point > cutoff:
        raise BackfillError('观测晚于截点，不能进入本班')
    return ticket, units, point


def guard_cumulative(ticket, units, done_map, issued_map):
    """累计实做不得超过该单据的签发安排。"""
    already = done_map.get(ticket, 0)
    if already + units > issued_map[ticket]:
        raise BackfillError(
            f'累计实做 {already + units} 超过签发安排 {issued_map[ticket]}，重复回填不会新增实做数')


def summarize(receipt, entries):
    """依据凭证与回填流水汇总每张已签发单据的执行情况。"""
    issued_map = {row['ticket']: row['units'] for row in receipt.plan['rows'] if row['units'] > 0}
    done_map = {ticket: 0 for ticket in issued_map}
    for entry in entries:
        if entry.ticket in done_map:
            done_map[entry.ticket] += entry.units
    rows = {row['ticket']: row for row in receipt.plan['rows']}
    by_ticket = {}
    for ticket, issued in issued_map.items():
        row = rows[ticket]
        by_ticket[ticket] = TicketExecution(
            ticket, row['group'], row['zone'], issued, done_map[ticket])
    return ExecutionSummary(
        receipt.fingerprint, receipt.plan['cutoff'],
        sum(issued_map.values()), sum(done_map.values()), by_ticket)


def decide_carry(summary, candidate_map):
    """对未做完的已签发单位逐单决定继续占用、退回复核或释放。

    candidate_map: 新班证据中仍可识别的同号单据预测候选
                   （Candidate），键为 ticket。
    证据无效（隔离/消失/被新修订替换后无法重建）→ review；
    证据有效且风险仍达阈值且仍有需求 → continue；
    证据有效但风险已不达阈值 → release。
    """
    decisions = []
    for ticket, item in sorted(summary.by_ticket.items()):
        if item.remaining <= 0:
            continue
        candidate = candidate_map.get(ticket)
        if candidate is None:
            decisions.append(CarryDecision(
                ticket, item.group, item.zone, item.remaining, 'review',
                '新班证据中该单据缺失或已被隔离，退回复核'))
            continue
        if candidate.held:
            decisions.append(CarryDecision(
                ticket, candidate.group, candidate.zone, item.remaining, 'review',
                candidate.held, candidate.value, candidate.score, candidate.novelty,
                candidate.requested))
            continue
        if candidate.requested <= 0:
            decisions.append(CarryDecision(
                ticket, candidate.group, candidate.zone, item.remaining, 'release',
                '证据有效但当前无调度需求，释放新班资源',
                candidate.value, candidate.score, candidate.novelty, candidate.requested))
            continue
        if candidate.value < candidate.limit:
            decisions.append(CarryDecision(
                ticket, candidate.group, candidate.zone, item.remaining, 'release',
                '复验风险已低于阈值，释放新班资源',
                candidate.value, candidate.score, candidate.novelty, candidate.requested))
            continue
        decisions.append(CarryDecision(
            ticket, candidate.group, candidate.zone, item.remaining, 'continue',
            '证据有效且复验风险仍达阈值，继续占用新班资源',
            candidate.value, candidate.score, candidate.novelty, candidate.requested))
    return decisions


def carry_reservation(decisions):
    """继续占用的单位在新班额度中预留；复核与释放不占额度。"""
    reserved = {}
    for decision in decisions:
        if decision.action == 'continue':
            reserved[decision.ticket] = decision.remaining
    return reserved


def incomplete_groups(summary):
    """同一上瓶组还有未做单位时，整组按未完成交班。"""
    groups = {}
    for item in summary.by_ticket.values():
        if item.remaining > 0:
            groups.setdefault(item.group, set()).add(item.ticket)
    return groups

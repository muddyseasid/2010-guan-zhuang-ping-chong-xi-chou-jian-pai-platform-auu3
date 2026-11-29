"""交班封账与执行回填的领域规则测试。"""
from dataclasses import replace
from datetime import datetime, timezone
import pytest

from glass_rinse.bottle_samples.service import Candidate, wanted
from glass_rinse.failure_bayes.service import predict
from glass_rinse.quality_dockets.records import Receipt
from glass_rinse.shift_handoff.domain import (
    BackfillEntry, BackfillError, CarryDecision, decide_carry,
    guard_cumulative, incomplete_groups, summarize, validate_backfill,
)

CUTOFF = datetime(2026, 11, 29, tzinfo=timezone.utc)


def make_receipt(plan, fingerprint='fp-1'):
    return Receipt(1, fingerprint, '2026-11-29T00:00:00+00:00', '交班甲', None, {}, plan)


def issued_plan(bench):
    plan, _ = bench.preview()
    return plan


def candidate_for(bench, row, limit):
    return wanted(row, predict(bench.model, row), limit, bench.slack)


def test_backfill_rejects_ticket_not_on_issued_receipt(bench):
    plan = issued_plan(bench)
    issued = {row['ticket']: row['units'] for row in plan['rows'] if row['units'] > 0}
    missing = next(row.ticket for row in bench.split.pending if row.ticket not in issued)
    with pytest.raises(BackfillError, match='已签发'):
        validate_backfill(missing, 1, CUTOFF, CUTOFF, issued)


def test_backfill_rejects_late_observation(bench):
    plan = issued_plan(bench)
    ticket = next(row['ticket'] for row in plan['rows'] if row['units'] > 0)
    issued = {row['ticket']: row['units'] for row in plan['rows'] if row['units'] > 0}
    late = datetime(2026, 11, 29, 0, 0, 1, tzinfo=timezone.utc)
    with pytest.raises(BackfillError, match='晚于截点'):
        validate_backfill(ticket, 1, late, CUTOFF, issued)


def test_cumulative_done_never_exceeds_issued(bench):
    plan = issued_plan(bench)
    ticket, units = next((row['ticket'], row['units']) for row in plan['rows'] if row['units'] > 0)
    issued = {ticket: units}
    guard_cumulative(ticket, units, {}, issued)
    with pytest.raises(BackfillError, match='超过签发安排'):
        guard_cumulative(ticket, 1, {ticket: units}, issued)


def test_summary_marks_open_groups_with_remaining_units(bench):
    plan = issued_plan(bench)
    receipt = make_receipt(plan)
    first_issued = next(row for row in plan['rows'] if row['units'] > 0)
    entries = [BackfillEntry(first_issued['ticket'], 1, None, '操作员', 'k', 't')]
    summary = summarize(receipt, entries)
    assert summary.issued_units == plan['allocated']
    assert summary.done_units == sum(entry.units for entry in entries)
    assert summary.remaining_units == summary.issued_units - summary.done_units
    assert summary.sealed is False
    groups = incomplete_groups(summary)
    assert groups  # 同一上瓶组仍有未做单位
    assert all(summary.by_ticket[t].remaining > 0 for tickets in groups.values() for t in tickets)


def test_decide_carry_continues_when_evidence_valid_and_risk_above_limit(bench):
    plan = issued_plan(bench)
    receipt = make_receipt(plan)
    summary = summarize(receipt, [])
    high = next(row for row in plan['rows'] if row['units'] > 0 and row['prediction'] >= plan['limit'])
    rows = {row.ticket: row for row in bench.split.pending}
    decisions = decide_carry(summary, {high['ticket']: candidate_for(bench, rows[high['ticket']], plan['limit'])})
    target = next(item for item in decisions if item.ticket == high['ticket'])
    assert target.action == 'continue'
    assert target.remaining == high['units']


def test_decide_carry_releases_when_risk_falls_below_limit(bench):
    plan = issued_plan(bench)
    # 2010-227 在现有证据下风险低于阈值且仍有需求，是释放分支样本
    row = next(row for row in bench.split.pending if row.ticket == '2010-227')
    receipt = make_receipt(plan)
    summary = summarize(receipt, [])
    # 把该单纳入“未做完的已签发单位”
    item = summary.by_ticket[next(iter(summary.by_ticket))]
    summary.by_ticket['2010-227'] = replace(item, ticket='2010-227')
    candidate = candidate_for(bench, row, plan['limit'])
    assert candidate.requested > 0 and not candidate.held and candidate.value < plan['limit']
    decisions = decide_carry(summary, {'2010-227': candidate})
    target = next(item for item in decisions if item.ticket == '2010-227')
    assert target.action == 'release'


def test_decide_carry_returns_to_review_when_evidence_disappears(bench):
    plan = issued_plan(bench)
    receipt = make_receipt(plan)
    summary = summarize(receipt, [])
    decisions = decide_carry(summary, {})  # 新班证据中全部缺失/隔离
    assert decisions and all(item.action == 'review' for item in decisions)


def test_decide_carry_returns_to_review_when_evidence_invalid(bench):
    plan = issued_plan(bench)
    receipt = make_receipt(plan)
    summary = summarize(receipt, [])
    ticket = next(iter(summary.by_ticket))
    row = next(row for row in bench.split.pending if row.ticket == ticket)
    invalid = replace(row, zone='从未出现区域')
    candidate = candidate_for(bench, invalid, plan['limit'])
    assert candidate.held == '新作业区域'
    decisions = decide_carry(summary, {ticket: candidate})
    assert next(item for item in decisions if item.ticket == ticket).action == 'review'


def test_reservation_only_contains_continue_decisions(bench):
    decisions = [
        CarryDecision('a', 'g', 'z', 1, 'continue', 'x'),
        CarryDecision('b', 'g', 'z', 2, 'review', 'x'),
        CarryDecision('c', 'g', 'z', 3, 'release', 'x'),
    ]
    from glass_rinse.shift_handoff.domain import carry_reservation
    assert carry_reservation(decisions) == {'a': 1}

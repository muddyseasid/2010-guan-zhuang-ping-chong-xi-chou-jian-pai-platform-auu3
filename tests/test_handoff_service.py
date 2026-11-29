"""执行回填台账与交班封账的集成测试。"""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import pytest

from glass_rinse.quality_dockets.records import Stale
from glass_rinse.quality_dockets.service import Register
from glass_rinse.shift_handoff.domain import BackfillError
from glass_rinse.shift_handoff.service import HandoffRegister
from glass_rinse.workbench import Workbench


@pytest.fixture
def issued(tmp_path, bench):
    state = tmp_path / 'state.sqlite3'
    plan, fingerprint = bench.preview()
    receipt, _ = Register(state).commit(plan, fingerprint, None, '交班甲')
    return HandoffRegister(state), bench, receipt, plan


def issued_tickets(plan):
    return [(row['ticket'], row['units']) for row in plan['rows'] if row['units'] > 0]


def test_backfill_requires_issued_receipt(tmp_path, bench):
    handoff = HandoffRegister(tmp_path / 'fresh.sqlite3')
    with pytest.raises(BackfillError, match='尚无签发凭证'):
        handoff.backfill('2010-252', 1, None, '操作员', 'k1')


def test_only_issued_units_can_be_backfilled(issued):
    handoff, bench, receipt, plan = issued
    not_issued = next(row.ticket for row in bench.split.pending
                      if row.ticket not in dict(issued_tickets(plan)))
    with pytest.raises(BackfillError, match='已签发'):
        handoff.backfill(not_issued, 1, None, '操作员', 'k1')


def test_duplicate_backfill_does_not_add_units(issued):
    handoff, bench, receipt, plan = issued
    ticket, units = issued_tickets(plan)[0]
    entry, created = handoff.backfill(ticket, 1, plan['cutoff'], '操作员', 'idem-1')
    assert created and entry.units == 1
    again, duplicate = handoff.backfill(ticket, 1, plan['cutoff'], '操作员', 'idem-1')
    assert not duplicate and again == entry
    _, summary, entries = handoff.execution()
    assert summary.by_ticket[ticket].done == 1
    assert len(entries) == 1


def test_cumulative_backfill_cannot_exceed_issued(issued):
    handoff, bench, receipt, plan = issued
    ticket, units = issued_tickets(plan)[0]
    handoff.backfill(ticket, units, None, '操作员', 'full')
    with pytest.raises(BackfillError, match='超过签发安排'):
        handoff.backfill(ticket, 1, None, '操作员', 'overflow')
    _, summary, _ = handoff.execution()
    assert summary.by_ticket[ticket].done == units


def test_late_observation_is_refused(issued):
    handoff, bench, receipt, plan = issued
    ticket, _ = issued_tickets(plan)[0]
    with pytest.raises(BackfillError, match='晚于截点'):
        handoff.backfill(ticket, 1, '2026-11-30T00:00:01+00:00', '操作员', 'late')


def test_concurrent_idempotent_backfill_is_single_write(issued):
    handoff, bench, receipt, plan = issued
    ticket, units = issued_tickets(plan)[0]
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(
            lambda n: handoff.backfill(ticket, 1, None, '操作员', f'same-key'),
            range(4)))
    assert sum(created for _, created in results) == 1
    _, summary, entries = handoff.execution()
    assert len(entries) == 1 and summary.by_ticket[ticket].done == 1


def test_partial_execution_is_unsealed_and_keeps_previous_receipt(issued):
    handoff, bench, receipt, plan = issued
    ticket, _ = issued_tickets(plan)[0]
    handoff.backfill(ticket, 1, None, '操作员', 'partial')
    report, created = handoff.close_shift(bench, '交班甲')
    assert created and report['sealed'] is False
    assert report['remaining_units'] == plan['allocated'] - 1
    assert report['receipt'] == receipt.fingerprint  # 上一版凭证保留
    # 未执行数原样可回查
    _, summary, _ = handoff.execution()
    assert summary.remaining_units == report['remaining_units']
    assert report['open_groups']  # 同组仍有未做单位，按未完成交班


def test_close_shift_is_idempotent_on_unchanged_evidence(issued):
    handoff, bench, _, _ = issued
    first, created = handoff.close_shift(bench, '交班甲')
    second, again = handoff.close_shift(bench, '交班甲')
    assert created and not again and first == second


def test_carry_decisions_partition_all_remaining_tickets(issued):
    handoff, bench, receipt, plan = issued
    report, _ = handoff.close_shift(bench, '交班甲')
    decided = {item['ticket'] for item in report['carry']}
    open_tickets = {ticket for group in report['open_groups'].values() for ticket in group}
    assert decided == open_tickets
    assert {item['action'] for item in report['carry']} <= {'continue', 'review', 'release'}


def test_next_shift_plan_locks_reservation_without_overdraw(issued):
    handoff, bench, receipt, plan = issued
    report, _ = handoff.close_shift(bench, '交班甲')
    next_plan, _ = bench.next_shift_plan(report)
    assert next_plan['carried'] == sum(report['reservation'].values())
    assert next_plan['resource_use'] <= next_plan['capacity']
    for row in next_plan['rows']:
        if row['ticket'] in report['reservation']:
            assert row['carried'] and row['units'] == report['reservation'][row['ticket']]
        else:
            assert not row['carried']


def test_review_and_release_do_not_reserve_capacity(issued):
    handoff, bench, receipt, plan = issued
    report, _ = handoff.close_shift(bench, '交班甲')
    reserved = set(report['reservation'])
    for item in report['carry']:
        if item['action'] in {'review', 'release'}:
            assert item['ticket'] not in reserved


def test_reservation_beyond_capacity_fails_loud(issued):
    handoff, bench, receipt, plan = issued
    report, _ = handoff.close_shift(bench, '交班甲')
    # 预留总额按各单需求锁定，额度小于预留总额时必须显式报错而非静默丢弃
    assert sum(report['reservation'].values()) > 1
    with pytest.raises(RuntimeError, match='接班预留'):
        bench.preview(1, plan['limit'], reservation=report['reservation'])


def test_full_completion_seals_shift(issued):
    handoff, bench, receipt, plan = issued
    _, summary, _ = handoff.execution()
    for ticket, item in summary.by_ticket.items():
        if item.remaining:
            handoff.backfill(ticket, item.remaining, None, '操作员', f'done-{ticket}')
    report, _ = handoff.close_shift(bench, '交班乙')
    assert report['sealed'] is True
    assert report['remaining_units'] == 0 and report['carry'] == []
    next_plan, _ = bench.next_shift_plan(report)
    assert next_plan['carried'] == 0 and next_plan['handoff_sealed'] is True


def test_stale_receipt_reference_blocks_close(issued):
    handoff, bench, _, _ = issued
    with pytest.raises(Stale):
        handoff.close_shift(bench, '交班甲', expected_receipt='not-the-active-fingerprint')
    # 失败后上一版凭证与未执行数保留
    _, summary, entries = handoff.execution()
    assert entries == [] and summary.done_units == 0


def test_reopened_register_keeps_backfills(issued, tmp_path):
    handoff, bench, receipt, plan = issued
    ticket, units = issued_tickets(plan)[0]
    handoff.backfill(ticket, 1, None, '操作员', 'persist')
    reopened = HandoffRegister(handoff.path)
    _, summary, entries = reopened.execution()
    assert len(entries) == 1 and summary.by_ticket[ticket].done == 1
    assert reopened.history_handoffs() == handoff.history_handoffs()


def test_missing_evidence_in_next_shift_returns_to_review_without_reserving(issued, tmp_path):
    handoff, bench, receipt, plan = issued
    target = issued_tickets(plan)[1][0]
    payload = deepcopy(bench.payload)
    payload['tickets'] = [row for row in payload['tickets'] if row['ticket'] != target]
    next_bench = Workbench(payload)
    report, _ = handoff.close_shift(next_bench, '交班甲')
    decision = next(item for item in report['carry'] if item['ticket'] == target)
    assert decision['action'] == 'review'
    assert target not in report['reservation']
    next_plan, _ = next_bench.next_shift_plan(report)
    assert all(not row.get('carried') for row in next_plan['rows'] if row['ticket'] == target)


def test_risk_below_threshold_releases_capacity(issued, tmp_path):
    from glass_rinse.rinse_intake.service import signature
    handoff, bench, receipt, plan = issued
    # 2010-227 在现有证据下风险低于阈值，将其纳入签发以触发释放分支
    for row in plan['rows']:
        if row['ticket'] == '2010-227':
            row['units'] = 1
            row['status'] = '已安排'
    plan['allocated'] = sum(row['units'] for row in plan['rows'])
    state = tmp_path / 'release.sqlite3'
    Register(state).commit(plan, signature(plan), None, '交班甲')
    release_register = HandoffRegister(state)
    report, _ = release_register.close_shift(bench, '交班甲')
    decision = next(item for item in report['carry'] if item['ticket'] == '2010-227')
    assert decision['action'] == 'release'
    assert '2010-227' not in report['reservation']
    next_plan, _ = bench.next_shift_plan(report)
    assert all(not row.get('carried') for row in next_plan['rows']
               if row['ticket'] == '2010-227')

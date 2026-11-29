import csv
from io import StringIO
import pytest
from fastapi.testclient import TestClient
from glass_rinse.webapi import app


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv('APP_STATE', str(tmp_path))
    return TestClient(app)


def test_runtime_routes(client):
    assert client.get('/healthz').json()['trained'] > 24
    assert client.get('/api/profile').json()['excluded']
    assert client.get('/api/model/audit').json()['audit'] > 8


def test_export_preserves_ticket_set(client):
    result = client.get('/api/plan').json()['plan']['rows']
    rows = csv.DictReader(StringIO(client.get('/api/export').text))
    assert {line['单号'] for line in rows} == {row['ticket'] for row in result}


def test_evidence_is_traceable(client):
    row = client.get('/api/plan').json()['plan']['rows'][0]
    detail = client.get('/api/tickets/'+row['ticket']).json()
    assert list(detail['measurements'].values()) == row['readings']
    assert client.get('/api/tickets/not-here').status_code == 404


def test_default_work_can_be_issued(client):
    preview = client.get('/api/plan').json()
    assert preview['plan']['allocated'] > 0
    response = client.post('/api/plan/issue', json={'fingerprint':preview['fingerprint'],'operator':'验收员'})
    assert response.status_code == 200, response.text
    assert response.json()['receipt']['evidence']['source_hash'] == preview['plan']['source_hash']
    assert client.get('/api/receipts').json()['items'][0]['fingerprint'] == preview['fingerprint']


def test_invalid_capacity_returns_business_error(client):
    assert client.get('/api/plan?capacity=-1').status_code == 422


def test_hold_does_not_become_receipt(client):
    zero = client.get('/api/plan?capacity=0').json()
    response = client.post('/api/plan/issue',json={'capacity':0,'fingerprint':zero['fingerprint'],'operator':'验收员'})
    assert response.status_code == 409
    assert not client.get('/api/receipts').json()['items']


def _issue_default(client):
    preview = client.get('/api/plan').json()
    response = client.post('/api/plan/issue',
                           json={'fingerprint': preview['fingerprint'], 'operator': '验收员'})
    assert response.status_code == 200, response.text
    return preview['plan']


def test_execution_requires_issued_receipt(client):
    assert client.get('/api/execution').status_code == 404
    response = client.post('/api/execution/backfill',
                           json={'ticket': '2010-252', 'units': 1, 'operator': '操作员', 'idem': 'k0'})
    assert response.status_code == 409


def test_backfill_only_accepts_issued_units_and_is_idempotent(client):
    plan = _issue_default(client)
    ticket = next(row['ticket'] for row in plan['rows'] if row['units'] > 0)
    first = client.post('/api/execution/backfill',
                        json={'ticket': ticket, 'units': 1, 'operator': '操作员', 'idem': 'k1'})
    assert first.status_code == 200 and first.json()['created'] is True
    again = client.post('/api/execution/backfill',
                        json={'ticket': ticket, 'units': 1, 'operator': '操作员', 'idem': 'k1'})
    assert again.json()['created'] is False
    overview = client.get('/api/execution').json()
    assert overview['done_units'] == 1 and overview['sealed'] is False
    target = next(row for row in overview['by_ticket'] if row['ticket'] == ticket)
    assert target['done'] == 1 and target['remaining'] == target['issued'] - 1


def test_backfill_rejects_unsigned_ticket_and_late_observation(client):
    plan = _issue_default(client)
    unsigned = next(row['ticket'] for row in plan['rows'] if row['units'] == 0)
    refused = client.post('/api/execution/backfill',
                          json={'ticket': unsigned, 'units': 1, 'operator': '操作员', 'idem': 'k2'})
    assert refused.status_code == 409
    ticket = next(row['ticket'] for row in plan['rows'] if row['units'] > 0)
    late = client.post('/api/execution/backfill',
                       json={'ticket': ticket, 'units': 1, 'operator': '操作员', 'idem': 'k3',
                             'observed': '2026-11-30T00:00:01+00:00'})
    assert late.status_code == 409 and '晚于截点' in late.json()['detail']


def test_handoff_close_builds_executable_next_shift_plan(client):
    plan = _issue_default(client)
    ticket = next(row['ticket'] for row in plan['rows'] if row['units'] > 0)
    client.post('/api/execution/backfill',
                json={'ticket': ticket, 'units': 1, 'operator': '操作员', 'idem': 'k4'})
    response = client.post('/api/handoff/close', json={'operator': '交班甲'})
    assert response.status_code == 200, response.text
    body = response.json()
    report, next_plan = body['report'], body['next_plan']
    assert report['sealed'] is False
    assert report['remaining_units'] == plan['allocated'] - 1
    assert next_plan['carried'] == sum(report['reservation'].values())
    assert next_plan['resource_use'] <= next_plan['capacity']
    assert next_plan['handoff_receipt'] == report['receipt']
    # 凭证、封账报告与工作台排台三者一致
    history = client.get('/api/handoff').json()['items']
    assert history[-1]['receipt'] == report['receipt']


def test_handoff_stale_reference_is_conflict_and_keeps_state(client):
    _issue_default(client)
    response = client.post('/api/handoff/close',
                           json={'operator': '交班甲', 'expected_receipt': 'stale'})
    assert response.status_code == 409
    assert client.get('/api/execution').json()['done_units'] == 0
    assert client.get('/api/handoff').json()['items'] == []


def test_full_backfill_seals_shift_and_releases_next_capacity(client):
    plan = _issue_default(client)
    overview = client.get('/api/execution').json()
    for row in overview['by_ticket']:
        if row['remaining']:
            client.post('/api/execution/backfill',
                        json={'ticket': row['ticket'], 'units': row['remaining'],
                              'operator': '操作员', 'idem': 'seal-' + row['ticket']})
    body = client.post('/api/handoff/close', json={'operator': '交班乙'}).json()
    assert body['report']['sealed'] is True
    assert body['next_plan']['carried'] == 0 and body['next_plan']['handoff_sealed'] is True

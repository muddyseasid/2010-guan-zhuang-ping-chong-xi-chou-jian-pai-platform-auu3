from functools import lru_cache
from pathlib import Path
import os

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .settings import SPEC
from .workbench import Workbench
from .quality_dockets.records import Missing, Stale, WriteConflict, export_plan
from .quality_dockets.service import Register
from .shift_handoff.domain import BackfillError, incomplete_groups
from .shift_handoff.service import HandoffRegister


class Preview(BaseModel):
    capacity: int | None = None
    limit: float | None = None


class Issue(Preview):
    fingerprint: str
    expected: str | None = None
    operator: str


class Backfill(BaseModel):
    ticket: str
    units: int
    observed: str | None = None
    operator: str
    idem: str


class CloseShift(BaseModel):
    operator: str
    expected_receipt: str | None = None
    capacity: int | None = None
    limit: float | None = None


@lru_cache(maxsize=1)
def work():
    return Workbench.fixture()


def register():
    location = Path(os.environ.get('APP_STATE', '.state')) / 'receipts.sqlite3'
    return Register(location)


def handoffs():
    location = Path(os.environ.get('APP_STATE', '.state')) / 'receipts.sqlite3'
    return HandoffRegister(location)


def prepared(capacity=None, limit=None):
    try:
        return work().preview(capacity, limit)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


app = FastAPI(title=SPEC['name'])
assets = Path(__file__).with_name('frontend')
if assets.is_dir():
    app.mount('/static', StaticFiles(directory=assets), name='static')

    @app.get('/', include_in_schema=False)
    def index():
        return FileResponse(assets / 'index.html')


@app.get('/healthz')
def health():
    result = work()
    return {'status': 'ready', 'service': SPEC['name'], 'trained': result.audit['training']}


@app.get('/api/profile')
def profile():
    return work().data_profile()


@app.get('/api/model/audit')
def audit():
    return work().audit


@app.get('/api/tickets/{ticket}')
def incident(ticket: str):
    try:
        return work().incident(ticket)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc


@app.get('/api/plan')
def show_plan(capacity: int | None = None, limit: float | None = None):
    result, fingerprint = prepared(capacity, limit)
    head = register().head()
    return {'plan': result, 'fingerprint': fingerprint, 'active': head.fingerprint if head else None,
            'zones': SPEC['zones'], 'features': SPEC['features']}


@app.get('/api/compare')
def compare_plan(capacity: int | None = None, limit: float | None = None):
    try:
        return work().compare(capacity, limit)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@app.post('/api/plan/issue')
def issue(request: Issue):
    result, _ = prepared(request.capacity, request.limit)
    try:
        receipt, created = register().commit(result, request.fingerprint, request.expected, request.operator)
    except WriteConflict as exc:
        raise HTTPException(409, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return {'created': created, 'receipt': receipt.brief()}


@app.get('/api/export')
def export(capacity: int | None = None, limit: float | None = None):
    result, _ = prepared(capacity, limit)
    return Response(export_plan(result), media_type='text/csv',
                    headers={'Content-Disposition': 'attachment; filename=shift-plan.csv'})


@app.get('/api/receipts')
def receipts(after: int = Query(0, ge=0), count: int = Query(20, ge=1, le=100)):
    batch = register().history(after, count)
    return {'items': [row.brief() for row in batch], 'after': batch[-1].sequence if batch else after}


@app.get('/api/receipts/{fingerprint}')
def receipt(fingerprint: str):
    try:
        result = register().lookup(fingerprint)
    except Missing as exc:
        raise HTTPException(404, str(exc)) from exc
    return {'receipt': result.brief(), 'plan': result.plan}


@app.post('/api/execution/backfill')
def execution_backfill(request: Backfill):
    try:
        entry, created = handoffs().backfill(
            request.ticket, request.units, request.observed, request.operator, request.idem)
    except BackfillError as exc:
        raise HTTPException(409, str(exc)) from exc
    except (ValueError, LookupError) as exc:
        raise HTTPException(422, str(exc)) from exc
    return {'created': created, 'entry': entry.__dict__}


@app.get('/api/execution')
def execution_overview():
    try:
        receipt, summary, entries = handoffs().execution()
    except Missing as exc:
        raise HTTPException(404, str(exc)) from exc
    return {'receipt': receipt.fingerprint, 'cutoff': summary.cutoff,
            'issued_units': summary.issued_units, 'done_units': summary.done_units,
            'remaining_units': summary.remaining_units, 'sealed': summary.sealed,
            'open_groups': {group: sorted(tickets) for group, tickets in
                            incomplete_groups(summary).items()},
            'by_ticket': [{**item.__dict__, 'remaining': item.remaining}
                          for item in summary.by_ticket.values()],
            'backfills': [entry.__dict__ for entry in entries]}


@app.post('/api/handoff/close')
def handoff_close(request: CloseShift):
    bench = work()
    try:
        report, created = handoffs().close_shift(
            bench, request.operator, request.expected_receipt)
        plan, fingerprint = bench.next_shift_plan(
            report, request.capacity, request.limit)
    except Stale as exc:
        raise HTTPException(409, str(exc)) from exc
    except BackfillError as exc:
        raise HTTPException(409, str(exc)) from exc
    except (ValueError, Missing, LookupError) as exc:
        raise HTTPException(422, str(exc)) from exc
    return {'created': created, 'report': report, 'next_plan': plan,
            'next_fingerprint': fingerprint}


@app.get('/api/handoff')
def handoff_history():
    return {'items': handoffs().history_handoffs()}

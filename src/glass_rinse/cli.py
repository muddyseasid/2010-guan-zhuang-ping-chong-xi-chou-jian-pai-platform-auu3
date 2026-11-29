import argparse
import json
from pathlib import Path
import sys

from .quality_dockets.records import Missing, Stale, WriteConflict, export_plan
from .quality_dockets.service import Register
from .shift_handoff.domain import BackfillError
from .shift_handoff.service import HandoffRegister
from .workbench import Workbench


def main(argv=None):
    parser = argparse.ArgumentParser(description='回放交班证据、复算及签发作业')
    parser.add_argument('--file', type=Path, help='自有交班证据 JSON，默认预置演练')
    parser.add_argument('--state', type=Path, default=Path('.state') / 'receipts.sqlite3')
    commands = parser.add_subparsers(dest='action', required=True)
    for action in ('preview', 'issue', 'export', 'compare'):
        sub = commands.add_parser(action)
        sub.add_argument('--capacity', type=int)
        sub.add_argument('--limit', type=float)
        if action == 'issue':
            sub.add_argument('--fingerprint', required=True)
            sub.add_argument('--expected')
            sub.add_argument('--operator', required=True)
    commands.add_parser('audit')
    commands.add_parser('profile')
    history = commands.add_parser('history')
    history.add_argument('--after', type=int, default=0)
    single = commands.add_parser('receipt')
    single.add_argument('fingerprint')
    backfill = commands.add_parser('backfill', help='回填已签发单位的现场实做')
    backfill.add_argument('--ticket', required=True)
    backfill.add_argument('--units', required=True, type=int)
    backfill.add_argument('--observed')
    backfill.add_argument('--operator', required=True)
    backfill.add_argument('--idem', required=True, help='幂等键，重复提交不会新增实做数')
    commands.add_parser('execution', help='查看最新凭证的执行回填汇总')
    close = commands.add_parser('close', help='班末交班封账并形成接班排台')
    close.add_argument('--operator', required=True)
    close.add_argument('--expected-receipt')
    close.add_argument('--capacity', type=int)
    close.add_argument('--limit', type=float)
    commands.add_parser('handoffs', help='查看历次交班封账报告')
    args = parser.parse_args(argv)
    try:
        if args.action == 'history':
            result = [row.brief() for row in Register(args.state).history(args.after)]
        elif args.action == 'receipt':
            row = Register(args.state).lookup(args.fingerprint)
            result = {'receipt': row.brief(), 'plan': row.plan}
        elif args.action in {'backfill', 'execution', 'close', 'handoffs'}:
            handoff = HandoffRegister(args.state)
            if args.action == 'backfill':
                entry, created = handoff.backfill(
                    args.ticket, args.units, args.observed, args.operator, args.idem)
                result = {'created': created, 'entry': entry.__dict__}
            elif args.action == 'execution':
                receipt, summary, entries = handoff.execution()
                result = {'receipt': receipt.fingerprint, 'sealed': summary.sealed,
                          'issued_units': summary.issued_units, 'done_units': summary.done_units,
                          'remaining_units': summary.remaining_units,
                          'by_ticket': [{**item.__dict__, 'remaining': item.remaining}
                                        for item in summary.by_ticket.values()],
                          'backfills': [entry.__dict__ for entry in entries]}
            elif args.action == 'handoffs':
                result = {'items': handoff.history_handoffs()}
            else:
                bench = Workbench(json.loads(args.file.read_text())) if args.file else Workbench.fixture()
                report, created = handoff.close_shift(bench, args.operator, args.expected_receipt)
                plan, fingerprint = bench.next_shift_plan(report, args.capacity, args.limit)
                result = {'created': created, 'report': report,
                          'next_plan': plan, 'next_fingerprint': fingerprint}
        else:
            bench = Workbench(json.loads(args.file.read_text())) if args.file else Workbench.fixture()
            if args.action == 'audit':
                result = bench.audit
            elif args.action == 'compare':
                result = bench.compare(args.capacity, args.limit)
            elif args.action == 'profile':
                result = bench.data_profile()
            else:
                plan, fingerprint = bench.preview(args.capacity, args.limit)
                if args.action == 'export':
                    sys.stdout.write(export_plan(plan))
                    return 0
                if args.action == 'issue':
                    row, created = Register(args.state).commit(plan, args.fingerprint, args.expected, args.operator)
                    result = {'created': created, 'receipt': row.brief()}
                else:
                    result = {'plan': plan, 'fingerprint': fingerprint}
        print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
        return 0
    except (ValueError, OSError, LookupError, WriteConflict, BackfillError, Stale) as exc:
        print(str(exc), file=sys.stderr)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())

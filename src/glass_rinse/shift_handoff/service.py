"""执行回填与交班封账的台账服务。

与签发凭证共用同一个 SQLite 数据文件，保证工作台回填、交班结论
与签发凭证一致：回填只认已签发单位，交班封账基于最新凭证与全部
回填流水重算，任何写入失败都保留上一版凭证和未执行数。
"""
from contextlib import contextmanager
from dataclasses import asdict
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3

from ..rinse_intake.service import canonical, instant, signature
from ..quality_dockets.records import Missing, Stale
from ..quality_dockets.service import Register
from . import domain


class HandoffRegister:
    def __init__(self, location):
        self.path = Path(location)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.issues = Register(location)
        with self.transaction(write=True) as db:
            db.execute('''CREATE TABLE IF NOT EXISTS backfills (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                idem TEXT NOT NULL UNIQUE,
                receipt_fp TEXT NOT NULL,
                ticket TEXT NOT NULL,
                units INTEGER NOT NULL,
                observed TEXT,
                operator TEXT NOT NULL,
                created TEXT NOT NULL,
                FOREIGN KEY(receipt_fp) REFERENCES receipts(fingerprint))''')
            db.execute('''CREATE TABLE IF NOT EXISTS handoffs (
                seq INTEGER PRIMARY KEY AUTOINCREMENT,
                fingerprint TEXT NOT NULL UNIQUE,
                created TEXT NOT NULL,
                operator TEXT NOT NULL,
                receipt_fp TEXT NOT NULL,
                sealed INTEGER NOT NULL,
                report TEXT NOT NULL,
                FOREIGN KEY(receipt_fp) REFERENCES receipts(fingerprint))''')

    @contextmanager
    def transaction(self, write=False):
        connection = sqlite3.connect(self.path, timeout=12, isolation_level=None)
        connection.row_factory = sqlite3.Row
        try:
            connection.execute('PRAGMA foreign_keys=ON')
            connection.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
            yield connection
            connection.commit()
        except BaseException:
            connection.rollback()
            raise
        finally:
            connection.close()

    # ------------------------------------------------------------------
    # 执行回填
    # ------------------------------------------------------------------
    def backfill(self, ticket, units, observed, operator, idem, cutoff=None):
        """登记一次现场实做回填。

        同一幂等键重试返回原记录且不新增实做数；只允许回填最新签发
        凭证上的单位，累计实做不得超过签发安排。
        """
        if not isinstance(idem, str) or not idem.strip() or len(idem.strip()) > 80:
            raise domain.BackfillError('幂等键须为 1–80 个字符')
        idem = idem.strip()
        if not isinstance(operator, str) or not operator.strip() or len(operator.strip()) > 40:
            raise ValueError('回填人须为 1–40 个字符')
        operator = operator.strip()
        point = None
        if observed is not None:
            point = instant(observed)
        with self.transaction(write=True) as db:
            duplicate = db.execute('SELECT * FROM backfills WHERE idem=?', (idem,)).fetchone()
            if duplicate:
                return self._entry(duplicate), False
            receipt = self.issues.load(
                db.execute('SELECT * FROM receipts ORDER BY seq DESC LIMIT 1').fetchone())
            if receipt is None:
                raise domain.BackfillError('尚无签发凭证，不能回填')
            boundary = instant(receipt.plan['cutoff']) if cutoff is None else instant(cutoff)
            issued_map = {row['ticket']: row['units']
                          for row in receipt.plan['rows'] if row['units'] > 0}
            ticket, units, point = domain.validate_backfill(
                ticket, units, point, boundary, issued_map)
            done = {row['ticket']: row['n'] for row in db.execute(
                'SELECT ticket, SUM(units) AS n FROM backfills '
                'WHERE receipt_fp=? GROUP BY ticket', (receipt.fingerprint,)).fetchall()}
            domain.guard_cumulative(ticket, units, done, issued_map)
            created = datetime.now(timezone.utc).isoformat()
            db.execute('''INSERT INTO backfills(idem,receipt_fp,ticket,units,observed,operator,created)
                          VALUES(?,?,?,?,?,?,?)''',
                       (idem, receipt.fingerprint, ticket, units,
                        point.isoformat() if point else None, operator, created))
            row = db.execute('SELECT * FROM backfills WHERE idem=?', (idem,)).fetchone()
            return self._entry(row), True

    def list_backfills(self, receipt_fp=None):
        with self.transaction() as db:
            if receipt_fp:
                rows = db.execute('SELECT * FROM backfills WHERE receipt_fp=? ORDER BY id',
                                  (receipt_fp,)).fetchall()
            else:
                rows = db.execute('SELECT * FROM backfills ORDER BY id').fetchall()
            return [self._entry(row) for row in rows]

    def execution(self, receipt=None):
        """汇总某凭证（默认最新凭证）的执行情况。"""
        with self.transaction() as db:
            if receipt is None:
                receipt = self.issues.load(
                    db.execute('SELECT * FROM receipts ORDER BY seq DESC LIMIT 1').fetchone())
            if receipt is None:
                raise Missing('尚无签发凭证')
            entries = [self._entry(row) for row in db.execute(
                'SELECT * FROM backfills WHERE receipt_fp=? ORDER BY id',
                (receipt.fingerprint,)).fetchall()]
            summary = domain.summarize(receipt, entries)
            return receipt, summary, entries

    # ------------------------------------------------------------------
    # 交班封账
    # ------------------------------------------------------------------
    def close_shift(self, bench, operator, expected_receipt=None):
        """班末封账：重算执行汇总并形成接班排台输入。

        bench 为接班工作台（沿用冲洗特征与留出验证重新拟合）。
        封账不删除任何回填；未做完时 sealed=False，上一版凭证与
        未执行数原样保留。
        """
        if not isinstance(operator, str) or not operator.strip() or len(operator.strip()) > 40:
            raise ValueError('交班人须为 1–40 个字符')
        operator = operator.strip()
        with self.transaction(write=True) as db:
            receipt = self.issues.load(
                db.execute('SELECT * FROM receipts ORDER BY seq DESC LIMIT 1').fetchone())
            if receipt is None:
                raise Missing('尚无签发凭证，无法交班')
            if expected_receipt is not None and expected_receipt != receipt.fingerprint:
                raise Stale('签发凭证已被其他交接更新，请重新回读')
            entries = [self._entry(row) for row in db.execute(
                'SELECT * FROM backfills WHERE receipt_fp=? ORDER BY id',
                (receipt.fingerprint,)).fetchall()]
            summary = domain.summarize(receipt, entries)
            candidate_map = self._candidates(bench, receipt, summary)
            decisions = domain.decide_carry(summary, candidate_map)
            open_groups = domain.incomplete_groups(summary)
            report = self._report(receipt, summary, decisions, open_groups, bench)
            fingerprint = signature(report)
            prior = db.execute('SELECT * FROM handoffs WHERE fingerprint=?',
                               (fingerprint,)).fetchone()
            if prior:
                return json.loads(prior['report']), False
            db.execute('''INSERT INTO handoffs(fingerprint,created,operator,receipt_fp,sealed,report)
                          VALUES(?,?,?,?,?,?)''',
                       (fingerprint, datetime.now(timezone.utc).isoformat(), operator,
                        receipt.fingerprint, 1 if summary.sealed else 0, canonical(report)))
            return report, True

    def history_handoffs(self):
        with self.transaction() as db:
            return [json.loads(row['report']) for row in
                    db.execute('SELECT * FROM handoffs ORDER BY seq').fetchall()]

    # ------------------------------------------------------------------
    # 内部辅助
    # ------------------------------------------------------------------
    def _candidates(self, bench, receipt, summary):
        """用接班工作台对未做完单据重新预测，找不到的单据视为证据失效。"""
        from ..bottle_samples.service import wanted
        from ..failure_bayes.service import predict
        limit = receipt.plan['limit']
        rows = {row.ticket: row for row in bench.split.pending}
        result = {}
        for ticket, item in summary.by_ticket.items():
            if item.remaining <= 0:
                continue
            row = rows.get(ticket)
            if row is None:
                continue
            result[ticket] = wanted(row, predict(bench.model, row), limit, bench.slack)
        return result

    @staticmethod
    def _entry(row):
        return domain.BackfillEntry(row['ticket'], row['units'], row['observed'],
                                    row['operator'], row['idem'], row['created'])

    def _report(self, receipt, summary, decisions, open_groups, bench):
        return {
            'receipt': receipt.fingerprint,
            'cutoff': receipt.plan['cutoff'],
            'next_cutoff': bench.cutoff.isoformat(),
            'sealed': summary.sealed,
            'limit': receipt.plan['limit'],
            'capacity': receipt.plan['capacity'],
            'issued_units': summary.issued_units,
            'done_units': summary.done_units,
            'remaining_units': summary.remaining_units,
            'open_groups': {group: sorted(tickets) for group, tickets in sorted(open_groups.items())},
            'execution': [{**asdict(item), 'remaining': item.remaining}
                          for item in summary.by_ticket.values()],
            'carry': [asdict(item) for item in decisions],
            'reservation': domain.carry_reservation(decisions),
            'source_hash': bench.source_hash,
            'audit': bench.audit,
        }

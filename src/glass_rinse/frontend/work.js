const byId = (id) => document.getElementById(id);
let current;
let selected;
let visible = 9;
let version = 0;

function element(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (className) node.className = className;
  return node;
}
async function request(path, options) {
  const response = await fetch(path, options);
  const data = await response.json();
  if (!response.ok) throw new Error(typeof data.detail === 'string' ? data.detail : '输入或请求无效');
  return data;
}
const display = (value) => value == null ? '—' : Number(value).toLocaleString('zh-CN', {maximumFractionDigits: 3});
function conditions() {
  return {capacity: Number(byId('capacity').value), limit: Number(byId('limit').value)};
}
function metrics(root, entries) {
  root.replaceChildren();
  for (const [label, number] of entries) {
    const slot = element('div');
    slot.append(element('dt', label), element('dd', display(number)));
    root.append(slot);
  }
}
function zones() {
  const root = byId('viz');
  root.replaceChildren();
  const {plan, zones: regions} = current;
  for (const zone of regions) {
    const rows = plan.rows.filter((row) => row.zone === zone);
    const total = rows.reduce((sum, row) => sum + row.units, 0);
    const tile = element('button', undefined, 'zone');
    tile.setAttribute('aria-pressed', String(zone === byId('zone').value));
    tile.append(element('span', zone), element('output', display(total)), element('small', `${rows.length} 份证据`));
    const base = element('span', undefined, 'chart');
    const value = element('span');
    value.style.setProperty('--pct', `${plan.capacity ? Math.min(100, total / plan.capacity * 100) : 0}%`);
    base.append(value);
    const insight = regionGraphic(rows, plan, base);
    tile.append(insight);
    tile.addEventListener('click', () => {
      byId('zone').value = byId('zone').value === zone ? '' : zone;
      visible = 9;
      tickets();
      zones();
      [...root.children].find((candidate) => candidate.firstChild.textContent === zone)?.focus();
    });
    root.append(tile);
  }
}
function tickets() {
  const root = byId('tickets');
  root.replaceChildren();
  if (!current) return;
  const rows = current.plan.rows.filter((row) => (!byId('zone').value || row.zone === byId('zone').value) &&
    (!byId('stage').value || row.status === byId('stage').value));
  for (const row of rows.slice(0, visible)) {
    const item = element('li');
    const button = element('button', undefined, 'ticket');
    button.dataset.ticket = row.ticket;
    button.setAttribute('aria-current', String(selected === row.ticket));
    button.append(element('b', row.ticket), element('strong', row.status),
      element('small', `${row.zone} · ${row.reason} · ${display(row.prediction)} ${current.plan.unit}`));
    button.addEventListener('click', () => readTicket(row, button));
    item.append(button);
    root.append(item);
  }
  byId('count').textContent = rows.length ? `显示 ${Math.min(visible, rows.length)} / ${rows.length} 单` : '没有符合筛选条件的单据';
  byId('more').hidden = rows.length <= visible;
}
async function readTicket(row, button) {
  selected = row.ticket;
  document.querySelectorAll('button.ticket').forEach((other) => other.setAttribute('aria-current', String(other === button)));
  const place = byId('ticket-detail');
  place.replaceChildren(element('p', '读取现场数据'));
  try {
    const record = await request('/api/tickets/' + encodeURIComponent(row.ticket));
    if (selected !== row.ticket) return;
    const table = element('dl');
    for (const [name, measurement] of Object.entries(record.measurements)) table.append(element('dt', name), element('dd', display(measurement)));
    place.replaceChildren(element('h3', record.id), element('p', `${row.reason} · 安排 ${row.units}`), table,
      element('p', `修订 ${record.revision} · ${record.group}`));
    if (record.sensitivity?.length) {
      const hot = record.sensitivity[0];
      place.append(element('p', `最敏感读数 · ${hot.feature} · 变动 ${display(hot.spread)} ${current.plan.unit}`));
    }
  } catch (error) {
    if (selected === row.ticket) place.replaceChildren(element('p', error.message));
  }
}
async function preview(useDefaults = false) {
  const id = ++version;
  const params = useDefaults ? '' : new URLSearchParams(conditions()).toString();
  byId('publish').disabled = true;
  try {
    const snapshot = await request('/api/plan?' + params);
    if (id !== version) return;
    const oldZone = byId('zone').value;
    current = snapshot;
    const {plan, zones: allZones, active} = snapshot;
    byId('zone').replaceChildren(new Option('全部', ''), ...[...new Set([...allZones, ...plan.rows.map((row) => row.zone)])].map((name) => new Option(name, name)));
    if ([...byId('zone').options].some((option) => option.value === oldZone)) byId('zone').value = oldZone;
    byId('capacity').value = plan.capacity;
    byId('limit').value = plan.limit;
    byId('head').textContent = new Date(plan.cutoff).toLocaleString('zh-CN', { timeZone: 'Asia/Shanghai', hour12:false });
    byId('summary').textContent = `已安排 ${plan.resource_use} / ${plan.capacity} · ${plan.quarantined} 条证据已隔离`;
    const quality = plan.audit.detection ? ['异常命中率', plan.audit.detection.precision] : ['留出误差', plan.audit.loss];
    metrics(byId('audit'), [['训练', plan.audit.training], ['验证', plan.audit.audit], quality]);
    byId('status').textContent = active ? `当前已签发 ${active.slice(0, 10)}` : '尚无签发记录';
    byId('export').href = '/api/export?' + new URLSearchParams(conditions());
    byId('publish').disabled = !plan.allocated;
    if (selected) {
      selected = undefined;
      byId('ticket-detail').replaceChildren(element('p', '计划已更新，重新选择单据查看依据。'));
    }
    tickets();
    zones();
  } catch (error) {
    if (id === version) byId('status').textContent = error.message;
  }
}
byId('preview').addEventListener('submit', (event) => {event.preventDefault(); preview();});
for (const key of ['capacity','limit']) byId(key).addEventListener('input', () => {
  byId('publish').disabled = true;
  byId('status').textContent = '参数已改动，请先重算';
});
for (const key of ['zone','stage']) byId(key).addEventListener('change', () => {visible = 9; tickets(); zones();});
byId('more').addEventListener('click', () => {visible += 9; tickets();});
byId('issue').addEventListener('submit', async (event) => {
  event.preventDefault();
  if (!current || byId('publish').disabled) return;
  byId('publish').disabled = true;
  const expected = current.fingerprint;
  try {
    const response = await request('/api/plan/issue', {method:'POST', headers:{'Content-Type':'application/json'},
      body:JSON.stringify({...conditions(), fingerprint:current.fingerprint, expected:current.active, operator:byId('operator').value})});
    current.active = response.receipt.fingerprint;
    byId('status').textContent = `已签发 · 凭证 ${response.receipt.sequence} · ${response.receipt.operator}`;
  } catch (error) {byId('status').textContent = error.message;}
  finally {
    if (current?.fingerprint === expected && byId('status').textContent !== '参数已改动，请先重算') {
      byId('publish').disabled = !current.plan.allocated;
    }
  }
});
function regionGraphic(rows) {
  const selected = rows.filter((row) => row.units);
  const repeats = selected.filter((row) => row.route.includes('双样')).length;
  return element('span', `水样复核 ${repeats} 批`, 'plot-value');
}

const actionText = {continue: '继续占用', review: '退回复核', release: '释放'};
async function loadExecution() {
  const root = byId('execution');
  try {
    const data = await request('/api/execution');
    root.replaceChildren();
    root.append(element('p', `签发 ${data.issued_units} · 实做 ${data.done_units} · 未执行 ${data.remaining_units} · ${data.sealed ? '已封账' : '未完成交班'}`));
    const table = element('table');
    const head = element('thead');
    const headRow = element('tr');
    for (const name of ['上瓶批号', '签发', '实做', '未执行']) headRow.append(element('th', name));
    head.append(headRow);
    table.append(head);
    const body = element('tbody');
    for (const row of data.by_ticket.filter((item) => item.issued > 0)) {
      const tr = element('tr');
      tr.append(element('td', row.ticket), element('td', String(row.issued)),
        element('td', String(row.done)), element('td', String(row.remaining)));
      body.append(tr);
    }
    table.append(body);
    root.append(table);
    if (Object.keys(data.open_groups).length) {
      root.append(element('p', `未完成上瓶组：${Object.entries(data.open_groups).map(([group, tickets]) => `${group}（${tickets.join('、')}）`).join('；')}`));
    }
  } catch (error) {
    root.replaceChildren(element('p', error.message));
  }
}
byId('backfill').addEventListener('submit', async (event) => {
  event.preventDefault();
  const payload = {
    ticket: byId('bf-ticket').value.trim(),
    units: Number(byId('bf-units').value),
    observed: byId('bf-observed').value || null,
    operator: byId('bf-operator').value.trim(),
    idem: byId('bf-idem').value.trim(),
  };
  try {
    const data = await request('/api/execution/backfill', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(payload)});
    byId('handoff-status').textContent = data.created ? `已回填 ${payload.ticket} ${payload.units} 个实做` : '幂等键重复，未新增实做数';
    event.target.reset();
    loadExecution();
  } catch (error) {
    byId('handoff-status').textContent = error.message;
  }
});
byId('close').addEventListener('submit', async (event) => {
  event.preventDefault();
  try {
    const data = await request('/api/handoff/close', {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({operator: byId('close-operator').value.trim()}),
    });
    const {report, next_plan: nextPlan} = data;
    const lines = [
      `${report.sealed ? '封账完成' : '未完成交班'} · 未执行 ${report.remaining_units} · 接班预留 ${nextPlan.carried}`,
      ...report.carry.map((item) => {
        const tag = element('span', actionText[item.action], `tag ${item.action}`);
        const line = element('p');
        line.append(tag, document.createTextNode(`${item.ticket} ${item.remaining} 个 · ${item.reason}`));
        return line;
      }),
    ];
    const root = byId('handoff-status');
    root.replaceChildren(element('strong', lines.shift()), ...lines);
    current = {...current, plan: nextPlan};
    tickets();
    zones();
    loadExecution();
  } catch (error) {
    byId('handoff-status').textContent = error.message;
  }
});
preview(true).then(loadExecution);

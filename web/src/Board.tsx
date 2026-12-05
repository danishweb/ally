import type { BoardMsg, Cell, Column, List, Row, Slot } from './types';
import { humanize } from './types';

type Slots = Partial<Record<Slot, { col: Column; v: Cell }>>;

function slots(list: List, row: Row): Slots {
  const s: Slots = {};
  for (const col of list.columns) s[col.slot] ??= { col, v: row.cells[col.key] };
  return s;
}

function text(x?: { col: Column; v: Cell }) {
  if (!x || x.v == null || x.v === '') return '';
  return x.col.format === 'number' && typeof x.v === 'number' ? x.v.toLocaleString() : String(x.v);
}

/** Status slot: first flag, else status. Cards show a flag even without a status column. */
function statusLabel(row: Row, s: Slots) {
  if (row.flags[0]) return humanize(row.flags[0]);
  if (!s.status) return '';
  return humanize(row.status || text(s.status));
}

function Timer({ v, now, chip }: { v: Cell; now: number; chip?: boolean }) {
  const t = Date.parse(String(v));
  if (!Number.isFinite(t)) return null;
  const d = t - now;
  const late = d < 0;
  let label: string;
  if (late) label = `${Math.max(1, Math.floor(-d / 60000))}m late`;
  else {
    const sec = Math.floor(d / 1000);
    label = `${String(Math.floor(sec / 60)).padStart(2, '0')}:${String(sec % 60).padStart(2, '0')} left`;
  }
  return <span className={`timer${late ? ' late' : ''}${chip ? ' chip' : ''}`}>{label}</span>;
}

function Chip({ label, color }: { label: string; color: Row['color'] }) {
  return label ? <span className={`chip c-${color}`}><i />{label}</span> : null;
}

/** Changed rows get a new key per rev so their flash replays; others keep theirs (and scroll stays put). */
const rk = (row: Row, rev: number) => (row.changed ? `${row.id}@${rev}` : row.id);

function cls(row: Row, base: string) {
  return `${base} c-${row.color}${row.changed ? ' changed' : ''}`;
}

function Highlight({ list, row, now }: { list: List; row: Row; now: number }) {
  const s = slots(list, row);
  const status = statusLabel(row, s);
  return (
    <div className={cls(row, 'card highlight')}>
      <div className="card-top">
        {s.badge && <span className="badge">#{text(s.badge)}</span>}
        <span className="meta">{text(s.meta)}</span>
        <span className="spacer" />
        {s.timer ? <Timer v={s.timer.v} now={now} chip /> : <Chip label={status} color={row.color} />}
      </div>
      <div className="card-body">
        <span className="title">{text(s.title)}</span>
        <span className="value">{text(s.value)}</span>
      </div>
    </div>
  );
}

function Card({ list, row, now }: { list: List; row: Row; now: number }) {
  const s = slots(list, row);
  const status = statusLabel(row, s);
  const timerOnTop = !status && s.timer;
  return (
    <div className={cls(row, 'card')}>
      <div className="card-top">
        {s.badge && <span className="badge-text">#{text(s.badge)}</span>}
        <span className="spacer" />
        {status ? <Chip label={status} color={row.color} /> : timerOnTop && <Timer v={s.timer!.v} now={now} />}
      </div>
      <div className="card-body">
        <span className="title">{text(s.title)}</span>
        <span className="value">{text(s.value)}</span>
      </div>
      {(s.meta || (s.timer && !timerOnTop)) && (
        <div className="card-foot">
          <span className="meta">{text(s.meta)}</span>
          {s.timer && !timerOnTop && <Timer v={s.timer.v} now={now} />}
        </div>
      )}
    </div>
  );
}

function RowItem({ list, row, now }: { list: List; row: Row; now: number }) {
  const s = slots(list, row);
  return (
    <div className={cls(row, 'row')}>
      <span className="title">{text(s.title)}</span>
      {s.value ? <span className="value">{text(s.value)}</span>
        : s.timer ? <Timer v={s.timer.v} now={now} />
        : <Chip label={statusLabel(row, s)} color={row.color} />}
    </div>
  );
}

function Rows({ list, rows, now, rev }: { list: List; rows: Row[]; now: number; rev: number }) {
  if (list.style === 'cards') {
    return <div className="grid">{rows.map(r => <Card key={rk(r, rev)} list={list} row={r} now={now} />)}</div>;
  }
  return <div className="rows">{rows.map(r => <RowItem key={rk(r, rev)} list={list} row={r} now={now} />)}</div>;
}

function ListView({ list, now, rev }: { list: List; now: number; rev: number }) {
  const [first, ...rest] = list.rows;
  const hl = list.highlight_first && first;
  return (
    <section className={`list area-${list.area}`}>
      {hl && <>
        <h2>{list.highlight_first}</h2>
        <Highlight key={rk(first, rev)} list={list} row={first} now={now} />
      </>}
      <h2>{list.title}<span className="count">{hl ? rest.length : list.rows.length}</span></h2>
      <Rows list={list} rows={hl ? rest : list.rows} now={now} rev={rev} />
      {!list.rows.length && <p className="empty">—</p>}
    </section>
  );
}

export function Board({ board, now }: { board: BoardMsg; now: number }) {
  const main = board.lists.filter(l => l.area !== 'side');
  const side = board.lists.filter(l => l.area === 'side');
  return (
    <div className="board">
      <div className="main">{main.map(l => <ListView key={l.key} list={l} now={now} rev={board.rev} />)}</div>
      {side.length > 0 && (
        <aside className="side">
          {side.map(l => <ListView key={l.key} list={l} now={now} rev={board.rev} />)}
        </aside>
      )}
    </div>
  );
}

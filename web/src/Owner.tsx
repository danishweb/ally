import type { DraftsMsg, PackMsg, Section, SummaryMsg } from './types';
import { humanize } from './types';
import type { ClientMsg } from './types';

type Rec = Record<string, unknown>;

/** Generic table row: first text field on the left, first number (+ unit) on the right, `why` below. */
function TableRow({ r }: { r: Rec }) {
  const entries = Object.entries(r).filter(([k]) => k !== 'why' && k !== 'unit');
  const name = entries.find(([, v]) => typeof v === 'string')?.[1] as string | undefined;
  const num = entries.find(([, v]) => typeof v === 'number')?.[1] as number | undefined;
  const unit = typeof r.unit === 'string' ? ` ${r.unit}` : '';
  return (
    <li className="trow">
      <div className="trow-main">
        <span>{name ?? ''}</span>
        <span className="mono">{num != null ? `${num.toLocaleString()}${unit}` : ''}</span>
      </div>
      {typeof r.why === 'string' && <div className="why">{r.why}</div>}
    </li>
  );
}

function SectionCard({ s }: { s: Section }) {
  return (
    <div className="ocard">
      <h3>{s.title}</h3>
      {s.kind === 'table' && Array.isArray(s.value)
        ? <ul className="table">{(s.value as Rec[]).map((r, i) => <TableRow key={i} r={r} />)}</ul>
        : <p>{String(s.value ?? '')}</p>}
    </div>
  );
}

export function Owner({ pack, summary, drafts, send, onBack }: {
  pack: PackMsg | null; summary: SummaryMsg | null; drafts: DraftsMsg | null;
  send: (m: ClientMsg) => void; onBack: () => void;
}) {
  const items = (drafts?.items ?? []).filter(d => d.state !== 'dismissed');
  return (
    <div className="owner">
      <header className="ohead">
        <div className="orow">
          <button className="link" onClick={onBack}>← Back to board</button>
          <button onClick={() => send({ type: 'run_summary' })} disabled={summary?.state === 'working'}>Day so far</button>
        </div>
        <div className="orow">
          <span className="head-line"><span className="logo" aria-hidden="true"><svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true"><path d="M12 2.5 22 21h-4.6L12 10.6 6.6 21H2z" fill="currentColor"/><circle cx="12" cy="17.2" r="1.9" fill="currentColor"/></svg></span><span className="brand">Ally</span></span>
          <span className="muted">{pack?.title}</span>
        </div>
      </header>

      {summary?.state === 'working' && <div className="ocard muted">Working…</div>}
      {summary?.state === 'error' && <div className="ocard err">Could not make the summary. Try again.</div>}
      {summary?.state === 'done' && summary.sections?.map((s, i) => <SectionCard key={i} s={s} />)}

      {items.map(d => (
        <div className="ocard draft" key={d.id}>
          <h3>{humanize(`${d.recipient} ${d.purpose}`)} · draft</h3>
          <p className="draft-body">{d.body}</p>
          {d.state === 'pending' ? (
            <div className="actions">
              <button className="primary" onClick={() => send({ type: 'approve_draft', draft_id: d.id })}>Approve</button>
              <button onClick={() => send({ type: 'dismiss_draft', draft_id: d.id })}>Dismiss</button>
            </div>
          ) : (
            <div className="actions">
              <span className="chip c-green"><i />{humanize(d.state)}</span>
              {d.share_url && (
                <a className="button primary" href={d.share_url} target="_blank" rel="noopener noreferrer">Open in WhatsApp</a>
              )}
            </div>
          )}
        </div>
      ))}
    </div>
  );
}

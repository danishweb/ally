// DEV ONLY (?samples=kitchen|garage). Imported behind import.meta.env.DEV, so it never ships.
import kitchenPack from './dev-samples/kitchen-pack.json';
import kitchenBoard from './dev-samples/kitchen-board.json';
import garagePack from './dev-samples/garage-pack.json';
import garageBoard from './dev-samples/garage-board.json';
import session from './dev-samples/session.json';
import draftsPending from './dev-samples/drafts-pending.json';
import draftsApproved from './dev-samples/drafts-approved.json';
import summary from './dev-samples/summary.json';
import transcript from './dev-samples/transcript.json';
import type { BoardMsg, DraftsMsg, PackMsg, SessionMsg, SummaryMsg, TranscriptMsg } from './types';

/** Move countdown times so the earliest one is 2 minutes late, like the mockup. */
function shift(board: BoardMsg): BoardMsg {
  const b: BoardMsg = structuredClone(board);
  const cells = b.lists.flatMap(l =>
    l.columns.filter(c => c.format === 'countdown').flatMap(c => l.rows.map(r => ({ r, k: c.key }))));
  const times = cells.map(({ r, k }) => Date.parse(String(r.cells[k]))).filter(Number.isFinite);
  if (!times.length) return b;
  const delta = Date.now() - (Math.min(...times) + 2 * 60_000);
  for (const { r, k } of cells) {
    const t = Date.parse(String(r.cells[k]));
    if (Number.isFinite(t)) r.cells[k] = new Date(t + delta).toISOString();
  }
  return b;
}

export function loadSamples(name: string) {
  const garage = name === 'garage';
  return {
    pack: (garage ? garagePack : kitchenPack) as PackMsg,
    board: shift((garage ? garageBoard : kitchenBoard) as BoardMsg),
    session: session as SessionMsg,
    drafts: draftsPending as DraftsMsg,
    draftsApproved: draftsApproved as DraftsMsg,
    summary: summary as SummaryMsg,
    transcript: transcript as TranscriptMsg,
  };
}

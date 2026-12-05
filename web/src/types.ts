// Message shapes from docs/INTERFACES.md (frozen). No domain words here.
export type Color = 'blue' | 'amber' | 'green' | 'red' | 'grey';
export type Slot = 'badge' | 'title' | 'value' | 'meta' | 'timer' | 'status';
export type Cell = string | number | null | undefined;

export interface Column { key: string; label: string; slot: Slot; format?: 'text' | 'number' | 'countdown' }
export interface Row { id: string; color: Color; status: string; flags: string[]; cells: Record<string, Cell>; changed?: boolean }
export interface List {
  key: string; title: string; area: 'main' | 'side'; style: 'cards' | 'rows';
  highlight_first?: string; columns: Column[]; rows: Row[];
}
export interface BoardMsg { type: 'board'; rev: number; lists: List[] }
export interface PackMsg { type: 'pack'; id: string; title: string; banner?: string; available: { id: string; title: string }[] }
export interface SessionMsg {
  type: 'session'; state: 'idle' | 'connecting' | 'live' | 'reconnecting' | 'switching' | 'error';
  message?: string; you_have_mic: boolean;
}
export interface TranscriptMsg { type: 'transcript'; who: 'user' | 'ally'; text: string; final: boolean }
export interface ActivityMsg { type: 'activity'; at: string; actor: string; text: string }
export interface Draft { id: string; recipient: string; purpose: string; body: string; state: string; share_url?: string }
export interface DraftsMsg { type: 'drafts'; items: Draft[] }
export interface Section { title: string; kind: 'text' | 'table'; value: unknown }
export interface SummaryMsg { type: 'summary'; state: 'working' | 'done' | 'error'; sections?: Section[] }
export interface ErrorMsg { type: 'error'; code: string; message: string }

export type ServerMsg =
  | PackMsg | SessionMsg | BoardMsg | TranscriptMsg | ActivityMsg | DraftsMsg | SummaryMsg | ErrorMsg
  | { type: 'interrupted' };

export type ClientMsg =
  | { type: 'hello'; client_id: string; presenter_key?: string }
  | { type: 'start_voice'; mode: 'open' | 'ptt' }
  | { type: 'stop_voice' | 'audio_pause' | 'ptt_down' | 'ptt_up' | 'run_summary' | 'reset_demo' }
  | { type: 'text_input'; text: string }
  | { type: 'switch_pack'; pack_id: string }
  | { type: 'approve_draft' | 'dismiss_draft'; draft_id: string };

/** "in_progress" -> "In progress". Generic, no domain words. */
export const humanize = (s: string) => {
  const t = s.replace(/_/g, ' ').trim();
  return t ? t[0].toUpperCase() + t.slice(1) : t;
};

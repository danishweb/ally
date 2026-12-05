import { useCallback, useEffect, useRef, useState } from 'react';
import type {
  ActivityMsg, BoardMsg, ClientMsg, DraftsMsg, ErrorMsg, PackMsg, ServerMsg, SessionMsg, SummaryMsg,
} from './types';

function clientId() {
  try {
    let id = localStorage.getItem('ally_client_id');
    if (!id) { id = crypto.randomUUID(); localStorage.setItem('ally_client_id', id); }
    return id;
  } catch { return crypto.randomUUID(); }
}

function presenterKey() {
  const m = location.hash.match(/key=([^&]+)/);
  return m ? decodeURIComponent(m[1]) : undefined;
}

export interface Line { user: string; ally: string }

/** One WebSocket to /ws: reconnects 1, 2, 4, 8 s, ignores stale board revs. */
export function useAlly(onAudio: (b: ArrayBuffer) => void, onInterrupt: () => void) {
  const [connected, setConnected] = useState(false);
  const [pack, setPack] = useState<PackMsg | null>(null);
  const [session, setSession] = useState<SessionMsg | null>(null);
  const [board, setBoard] = useState<BoardMsg | null>(null);
  const [drafts, setDrafts] = useState<DraftsMsg | null>(null);
  const [summary, setSummary] = useState<SummaryMsg | null>(null);
  const [line, setLine] = useState<Line>({ user: '', ally: '' });
  const [activity, setActivity] = useState<ActivityMsg[]>([]);
  const [error, setError] = useState<ErrorMsg | null>(null);

  const ws = useRef<WebSocket | null>(null);
  const cb = useRef({ onAudio, onInterrupt });
  cb.current = { onAudio, onInterrupt };
  const fake = useRef<((m: ClientMsg) => void) | null>(null);
  const allyText = useRef(''); // latest full ally text from the server
  const cut = useRef(''); // prefix spoken before an interruption, hidden from the line

  const handle = useCallback((m: ServerMsg) => {
    switch (m.type) {
      case 'pack': setPack(m); break;
      case 'session': setSession(m); break;
      case 'board': setBoard(m); break;
      case 'drafts': setDrafts(m); break;
      case 'summary': setSummary(m); break;
      case 'activity': setActivity(a => [m, ...a].slice(0, 5)); break;
      case 'error': setError(m); break;
      case 'interrupted':
        cb.current.onInterrupt();
        cut.current = allyText.current; // the server keeps appending after a cut-off reply
        break;
      case 'transcript': {
        // A new user turn starts a fresh line; partials replace, they don't append.
        if (m.who === 'user') { setLine({ user: m.text, ally: '' }); break; }
        allyText.current = m.text;
        const text = cut.current && m.text.startsWith(cut.current) ? m.text.slice(cut.current.length).trimStart() : m.text;
        if (m.final) cut.current = '';
        setLine(l => ({ ...l, ally: text }));
        break;
      }
    }
  }, []);

  useEffect(() => {
    const sample = import.meta.env.DEV ? new URLSearchParams(location.search).get('samples') : null;
    if (import.meta.env.DEV && sample) {
      void import('./samples').then(({ loadSamples }) => {
        const s = loadSamples(sample);
        [s.pack, s.session, s.board, s.drafts, s.transcript].forEach(m => handle(m as ServerMsg));
        setConnected(true);
        fake.current = m => {
          console.log('[sample mode] send', m);
          if (m.type === 'approve_draft') handle(s.draftsApproved);
          if (m.type === 'dismiss_draft') handle({ type: 'drafts', items: [] });
          if (m.type === 'run_summary') {
            handle({ type: 'summary', state: 'working' });
            setTimeout(() => handle(s.summary), 800);
          }
        };
      });
      return;
    }

    let stopped = false;
    let tries = 0;
    let timer: ReturnType<typeof setTimeout>;
    const connect = () => {
      const sock = new WebSocket(`${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}/ws`);
      sock.binaryType = 'arraybuffer';
      ws.current = sock;
      let lastRev = -1; // forgotten on each new connection
      sock.onopen = () => {
        tries = 0;
        setConnected(true);
        sock.send(JSON.stringify({ type: 'hello', client_id: clientId(), presenter_key: presenterKey() }));
      };
      sock.onmessage = e => {
        if (typeof e.data !== 'string') { cb.current.onAudio(e.data as ArrayBuffer); return; }
        let m: ServerMsg;
        try { m = JSON.parse(e.data); } catch { return; }
        if (m.type === 'board') { if (m.rev < lastRev) return; lastRev = m.rev; }
        handle(m);
      };
      sock.onclose = () => {
        setConnected(false);
        if (ws.current === sock) ws.current = null;
        if (!stopped) timer = setTimeout(connect, 1000 * 2 ** Math.min(tries++, 3));
      };
    };
    connect();
    return () => { stopped = true; clearTimeout(timer); ws.current?.close(); };
  }, [handle]);

  const send = useCallback((m: ClientMsg) => {
    if (fake.current) return fake.current(m);
    if (ws.current?.readyState === WebSocket.OPEN) ws.current.send(JSON.stringify(m));
  }, []);

  const sendAudio = useCallback((b: ArrayBuffer) => {
    if (ws.current?.readyState === WebSocket.OPEN) ws.current.send(b);
  }, []);

  return { connected, pack, session, board, drafts, summary, line, activity, error, setError, send, sendAudio };
}

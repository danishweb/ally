import { useEffect, useRef, useState } from 'react';
import { Board } from './Board';
import { Owner } from './Owner';
import { Player, startMic } from './audio';
import { useAlly } from './socket';
import type { SessionMsg } from './types';

const ERRORS: Record<string, string> = {
  presenter_only: 'Only the presenter can do that while Ally is live.',
};

function pill(connected: boolean, s: SessionMsg | null) {
  if (!connected) return { label: 'Offline', tone: 'grey' };
  if (!s) return { label: 'Connecting', tone: 'grey' };
  if (s.state === 'live') return s.you_have_mic ? { label: 'Listening', tone: 'green' } : { label: 'Live on another screen', tone: 'amber' };
  if (s.state === 'error') return { label: s.message || 'Error', tone: 'red' };
  return { label: s.message || s.state[0].toUpperCase() + s.state.slice(1), tone: s.state === 'idle' ? 'grey' : 'amber' };
}

const hhmm = (at: string) => {
  const t = Date.parse(at);
  return Number.isFinite(t) ? new Date(t).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }) : at;
};

export function App() {
  const player = useRef(new Player());
  const ally = useAlly(b => player.current.play(b), () => player.current.clear());
  const { connected, pack, session, board, drafts, summary, line, activity, error, setError, send, sendAudio } = ally;

  const [view, setView] = useState<'board' | 'owner'>(new URLSearchParams(location.search).get('view') === 'owner' ? 'owner' : 'board');
  const [now, setNow] = useState(Date.now());
  const [mode, setMode] = useState<'open' | 'ptt' | null>(null);
  const [muted, setMuted] = useState(false);
  const [typed, setTyped] = useState('');
  const gate = useRef({ mode: null as 'open' | 'ptt' | null, muted: false, held: false });
  const stopMic = useRef<(() => void) | null>(null);
  const demo = new URLSearchParams(location.search).has('demo');

  useEffect(() => { const t = setInterval(() => setNow(Date.now()), 1000); return () => clearInterval(t); }, []);
  useEffect(() => { gate.current.mode = mode; gate.current.muted = muted; }, [mode, muted]);
  useEffect(() => { if (error) { const t = setTimeout(() => setError(null), 5000); return () => clearTimeout(t); } }, [error, setError]);

  const endLocal = () => {
    stopMic.current?.(); stopMic.current = null;
    player.current.clear();
    gate.current.held = false;
    setMode(null); setMuted(false);
  };

  // Server ended our session, or someone else holds the mic: release the mic here.
  useEffect(() => {
    if (!mode || !session) return;
    if (session.state === 'idle' || session.state === 'error' || (session.state === 'live' && !session.you_have_mic)) endLocal();
  }, [session]); // eslint-disable-line react-hooks/exhaustive-deps

  const start = async (m: 'open' | 'ptt') => {
    player.current.unlock(); // inside the tap, so playback is allowed
    try {
      stopMic.current = await startMic(chunk => {
        const g = gate.current;
        if (g.mode === 'open' ? !g.muted : g.mode === 'ptt' && g.held) sendAudio(chunk);
      });
    } catch {
      setError({ type: 'error', code: 'mic', message: 'Microphone not available. Use the text box.' });
      return false;
    }
    setMode(m); gate.current.mode = m;
    send({ type: 'start_voice', mode: m });
    return true;
  };

  const stop = () => { send({ type: 'stop_voice' }); endLocal(); };

  const toggleMute = () => {
    if (!muted) send({ type: 'audio_pause' });
    setMuted(!muted);
  };

  const pttDown = async () => {
    if (!mode && !(await start('ptt'))) return;
    gate.current.held = true;
    send({ type: 'ptt_down' });
  };
  const pttUp = () => {
    if (!gate.current.held) return;
    gate.current.held = false;
    send({ type: 'ptt_up' });
  };

  const submitText = (e: React.FormEvent) => {
    e.preventDefault();
    const text = typed.trim();
    if (!text) return;
    send({ type: 'text_input', text });
    setTyped('');
  };

  const p = pill(connected, session);
  const footer = line.user || line.ally
    ? <>{line.user && <>“{line.user}”</>}{line.user && line.ally && ' → '}{line.ally}</>
    : activity[0]?.text ?? '';

  if (view === 'owner') {
    return <Owner pack={pack} summary={summary} drafts={drafts} send={send} onBack={() => setView('board')} />;
  }

  return (
    <div className="page">
      <header className="head">
        <div className="head-left">
          <div className="head-line">
            <span className="brand">Ally</span>
            {pack && <span className="pack-chip">{pack.title}</span>}
            <span className={`pill t-${p.tone}`}><span className="dot" />{p.label}</span>
          </div>
          {pack?.banner && <div className="banner">{pack.banner}</div>}
        </div>
        <div className="controls">
          {mode ? <button className="primary" onClick={stop}>Stop</button>
                : <button className="primary" onClick={() => void start('open')}>Start</button>}
          {mode !== 'ptt' && <button onClick={toggleMute} disabled={mode !== 'open'} aria-pressed={muted}>{muted ? 'Unmute' : 'Mute'}</button>}
          <button
            className={gate.current.held ? 'held' : ''}
            disabled={mode === 'open'}
            onPointerDown={() => void pttDown()} onPointerUp={pttUp} onPointerLeave={pttUp} onPointerCancel={pttUp}
          >Hold to talk</button>
          <button onClick={() => send({ type: 'reset_demo' })}>Reset</button>
          <button onClick={() => setView('owner')}>Owner</button>
          {demo && pack && pack.available.length > 1 && (
            <select aria-label="Switch" value={pack.id} onChange={e => send({ type: 'switch_pack', pack_id: e.target.value })}>
              {pack.available.map(a => <option key={a.id} value={a.id}>{a.title}</option>)}
            </select>
          )}
        </div>
      </header>

      {error && <div className="toast" role="alert">{ERRORS[error.code] ?? error.message}</div>}

      {board ? <Board board={board} now={now} /> : <p className="empty pad">{connected ? 'Waiting for the board…' : 'Connecting…'}</p>}

      <footer className="foot">
        {activity.length > 0 && (
          <ul className="strip">{activity.map((a, i) => <li key={i}><span className="mono">{hhmm(a.at)}</span> {a.text}</li>)}</ul>
        )}
        <div className="foot-line">
          <span className="said">{footer}</span>
          <form onSubmit={submitText} className="type">
            <input value={typed} onChange={e => setTyped(e.target.value)} placeholder="Type instead…" aria-label="Type a line" />
          </form>
          <span className="langs">Hindi · English</span>
        </div>
      </footer>
    </div>
  );
}

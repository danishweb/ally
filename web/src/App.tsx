import { useEffect, useRef, useState } from 'react';
import { Board } from './Board';
import { Owner } from './Owner';
import { Player, startMic } from './audio';
import { useAlly } from './socket';
import type { SessionMsg } from './types';

const Icon = ({ d }: { d: string }) => (
  <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" strokeWidth="2"
    strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d={d} /></svg>
);
const MIC = 'M12 3a3 3 0 0 0-3 3v6a3 3 0 0 0 6 0V6a3 3 0 0 0-3-3zM5 11a7 7 0 0 0 14 0M12 18v3';
const STOP = 'M7 7h10v10H7z';
const MUTE = 'M3 3l18 18M9 9v3a3 3 0 0 0 5.1 2.1M15 9.3V6a3 3 0 0 0-5.7-1.3M5 11a7 7 0 0 0 11.4 5.4M19 11a7 7 0 0 1-.6 2.8M12 18v3';
const HAND = 'M8 13V5a1.5 1.5 0 0 1 3 0v6m0-7a1.5 1.5 0 0 1 3 0v7m0-5a1.5 1.5 0 0 1 3 0v8a6 6 0 0 1-6 6h-1a6 6 0 0 1-5-2.7L3 14a1.5 1.5 0 0 1 2.5-1.6L8 15';
const RESET = 'M3 12a9 9 0 1 0 3-6.7L3 8M3 3v5h5';
const INFO = 'M12 22a10 10 0 1 0 0-20 10 10 0 0 0 0 20zM12 16v-4M12 8h.01';
const SEND = 'M5 12h14M13 6l6 6-6 6';
const KEYS = 'M3 6h18v12H3zM7 10h.01M11 10h.01M15 10h.01M7 14h10';
const USER = 'M20 21a8 8 0 0 0-16 0M12 13a4 4 0 1 0 0-8 4 4 0 0 0 0 8z';

const ERRORS: Record<string, string> = {
  presenter_only: 'Only the presenter can do that while Ally is live.',
};

function pill(connected: boolean, s: SessionMsg | null, micOn: boolean) {
  if (!connected) return micOn ? { label: 'Reconnecting…', tone: 'amber' } : { label: 'Offline', tone: 'grey' };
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
  const [held, setHeld] = useState(false);
  const [showType, setShowType] = useState(false);
  const wantPtt = useRef(false); // finger still down? (mic start is async)
  const gate = useRef({ mode: null as 'open' | 'ptt' | null, muted: false, held: false });
  const stopMic = useRef<(() => void) | null>(null);
  const demo = new URLSearchParams(location.search).has('demo');

  useEffect(() => { const t = setInterval(() => setNow(Date.now()), 1000); return () => clearInterval(t); }, []);
  useEffect(() => { gate.current.mode = mode; gate.current.muted = muted; }, [mode, muted]);
  useEffect(() => { if (error) { const t = setTimeout(() => setError(null), 5000); return () => clearTimeout(t); } }, [error, setError]);

  const endLocal = () => {
    stopMic.current?.(); stopMic.current = null;
    player.current.clear();
    gate.current.held = false; wantPtt.current = false;
    setHeld(false); setMode(null); setMuted(false);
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
    if (wantPtt.current || mode === 'open') return;
    wantPtt.current = true;
    if (!mode && !(await start('ptt'))) { wantPtt.current = false; return; }
    if (!wantPtt.current) return; // released while the mic was starting
    gate.current.held = true; setHeld(true);
    send({ type: 'ptt_down' });
  };
  const pttUp = () => {
    wantPtt.current = false;
    if (!gate.current.held) return;
    gate.current.held = false; setHeld(false);
    send({ type: 'ptt_up' });
  };
  const ptt = useRef({ pttDown, pttUp });
  ptt.current = { pttDown, pttUp };

  // Presenter on a laptop: hold Space to talk (not while typing).
  useEffect(() => {
    const typing = (e: KeyboardEvent) => e.target instanceof HTMLInputElement || e.target instanceof HTMLSelectElement;
    const down = (e: KeyboardEvent) => {
      if (e.code !== 'Space' || e.repeat || typing(e)) return;
      e.preventDefault(); void ptt.current.pttDown();
    };
    const up = (e: KeyboardEvent) => { if (e.code === 'Space' && !typing(e)) { e.preventDefault(); ptt.current.pttUp(); } };
    addEventListener('keydown', down); addEventListener('keyup', up);
    return () => { removeEventListener('keydown', down); removeEventListener('keyup', up); };
  }, []);

  const submitText = (e: React.FormEvent) => {
    e.preventDefault();
    const text = typed.trim();
    if (!text) return;
    send({ type: 'text_input', text });
    setTyped('');
  };

  const p = pill(connected, session, mode !== null);
  const footer = line.user || line.ally
    ? <>{line.user && <span className="you">“{line.user}”</span>}{line.ally && <span className="ally">{line.ally}</span>}</>
    : activity[0]?.text || <span className="muted">Press Start and talk, or type a line.</span>;

  if (view === 'owner') {
    return <Owner pack={pack} summary={summary} drafts={drafts} send={send} onBack={() => setView('board')} />;
  }

  const live = mode !== null;
  return (
    <div className={`page${live ? ' is-live' : ''}`}>
      <header className="head">
        <div className="head-left">
          <div className="head-line">
            <span className="logo" aria-hidden="true"><svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true"><path d="M12 2.5 22 21h-4.6L12 10.6 6.6 21H2z" fill="currentColor"/><circle cx="12" cy="17.2" r="1.9" fill="currentColor"/></svg></span>
            <span className="brand">Ally</span>
            {pack && <span className="pack-chip">{pack.title}</span>}
            <span className={`pill t-${p.tone}${p.tone === 'green' ? ' pulse' : ''}`}><span className="dot" />{p.label}</span>
          </div>
          {pack?.banner && <div className="banner">{pack.banner}</div>}
        </div>
        <nav className="controls" aria-label="Board">
          <button className="ghost" onClick={() => send({ type: 'reset_demo' })} aria-label="Reset"><Icon d={RESET} /><span className="lbl">Reset</span></button>
          <button className="ghost" onClick={() => setView('owner')} aria-label="Owner"><Icon d={USER} /><span className="lbl">Owner</span></button>
          <a className="button ghost" href={`${import.meta.env.BASE_URL}about.html`} aria-label="About"><Icon d={INFO} /><span className="lbl">About</span></a>
          {demo && pack && pack.available.length > 1 && (
            <select aria-label="Switch" value={pack.id} onChange={e => send({ type: 'switch_pack', pack_id: e.target.value })}>
              {pack.available.map(a => <option key={a.id} value={a.id}>{a.title}</option>)}
            </select>
          )}
        </nav>
      </header>

      {error && <div className="toast" role="alert">{ERRORS[error.code] ?? error.message}</div>}

      {board ? <Board board={board} now={now} /> : <p className="empty pad">{connected ? 'Waiting for the board…' : 'Connecting…'}</p>}

      {activity.length > 0 && (
        <ul className="strip">{activity.map((a, i) => <li key={i}><span className="mono">{hhmm(a.at)}</span> {a.text}</li>)}</ul>
      )}

      {/* Glass island: transcript + voice controls, always within thumb reach */}
      <footer className={`island${live ? ' live' : ''}${held ? ' held' : ''}${muted ? ' muted' : ''}`}>
        <div className="glow" aria-hidden="true" />
        <div className="said" aria-live="polite">{footer}</div>
        {showType && (
          <form onSubmit={submitText} className="type">
            <input autoFocus value={typed} onChange={e => setTyped(e.target.value)} placeholder="Type a line…" aria-label="Type a line" />
            <button className="send" type="submit" aria-label="Send"><Icon d={SEND} /></button>
          </form>
        )}
        <div className="dock">
          <button className="round" onClick={toggleMute} disabled={mode !== 'open'} aria-pressed={muted} aria-label={muted ? 'Unmute' : 'Mute'}>
            <Icon d={muted ? MIC : MUTE} /><span className="cap">{muted ? 'Unmute' : 'Mute'}</span>
          </button>
          {live
            ? <button className="mic on" onClick={stop}><span className="wave" aria-hidden="true"><i /><i /><i /><i /><i /></span>Stop</button>
            : <button className="mic" onClick={() => void start('open')}><Icon d={MIC} />Start</button>}
          <button
            className={`round${held ? ' held' : ''}`} aria-pressed={held} title="Or hold Space" aria-label="Hold to talk"
            disabled={mode === 'open'}
            onPointerDown={() => void pttDown()} onPointerUp={pttUp} onPointerLeave={pttUp} onPointerCancel={pttUp}
          ><Icon d={HAND} /><span className="cap">{held ? 'Talking' : 'Hold'}</span></button>
          <button className="round" onClick={() => setShowType(v => !v)} aria-pressed={showType} aria-label="Type instead">
            <Icon d={KEYS} /><span className="cap">Type</span>
          </button>
        </div>
      </footer>
    </div>
  );
}

import React, {useEffect, useRef, useState} from 'react';
import {request} from './api.js';

const QUICK = [[2, '2 min (try it)'], [30, '30 min'], [60, '1 hour'], [120, '2 hours'], [240, '4 hours']];
const clock = d => new Date(d).toLocaleTimeString('en-IN', {hour: 'numeric', minute: '2-digit'});
const span = ms => {
  const m = Math.round(Math.abs(ms) / 60000);
  if (m < 1) return 'less than a minute';
  return m < 60 ? `${m} min` : `${Math.floor(m / 60)} h${m % 60 ? ` ${m % 60} min` : ''}`;
};

/** "Back at the hotel by 7 pm." If the traveller hasn't tapped I'm safe by then, the server alerts the safety team.
 *  It needs nothing from the phone at that moment, so it still works if the phone is dead, lost or locked. */
export default function CheckIn({token, me, onChange, refresh}) {
  const c = me.checkin;
  const [minutes, setMinutes] = useState(60), [until, setUntil] = useState(''), [note, setNote] = useState('');
  const [busy, setBusy] = useState(false), [err, setErr] = useState(null), [now, setNow] = useState(Date.now());
  const buzzed = useRef(null);
  useEffect(() => {
    if (!c) return;
    const tick = setInterval(() => setNow(Date.now()), 1000), poll = setInterval(refresh, 15000);
    return () => { clearInterval(tick); clearInterval(poll); };
  }, [c?.id, refresh]); // eslint-disable-line
  const due = c ? new Date(c.due_at).getTime() : 0;
  useEffect(() => {  // buzz once when the time comes, if this page is open
    if (c && now >= due && buzzed.current !== c.due_at) { buzzed.current = c.due_at; navigator.vibrate?.([300, 150, 300]); }
  }, [now, due]); // eslint-disable-line
  const call = async (path, opts) => {
    setBusy(true); setErr(null);
    try { onChange(await request('/api/travellers/me/checkin' + path, {...opts, headers: {'X-Tracking-Token': token}})); }
    catch (e) { setErr(e.status ? e.message : 'No internet. Try again, or text your emergency contact.'); }
    finally { setBusy(false); }
  };
  const wanted = () => {
    if (!until) return minutes;
    const [H, M] = until.split(':').map(Number), d = new Date();
    d.setHours(H, M, 0, 0);
    if (d <= new Date()) d.setDate(d.getDate() + 1);
    return Math.max(1, Math.round((d - Date.now()) / 60000));
  };

  if (!c) return <section className="card checkin">
    <h2>Check-in timer</h2>
    <p className="muted">Going on a trek, somewhere quiet, or out late? Say when you'll be back. If you haven't tapped <b>I'm safe</b> by then,
      the safety team is alerted with your last location, even if your phone is off.</p>
    <label>Where are you going? <small>(optional)</small>
      <input value={note} onChange={e => setNote(e.target.value)} maxLength={80} placeholder="e.g. Laitlum trek, back at the hotel"/></label>
    <div className="checkin-when-pick">
      <div className="chips" role="group" aria-label="Check in within">{QUICK.map(([m, label]) =>
        <button key={m} type="button" className={!until && minutes === m ? 'chip on' : 'chip'} aria-pressed={!until && minutes === m}
          onClick={() => { setMinutes(m); setUntil(''); }}>{label}</button>)}</div>
      <label className="inline-label">or by <input type="time" value={until} onChange={e => setUntil(e.target.value)}/></label>
    </div>
    <p className="actions"><button disabled={busy} onClick={() => call('', {method: 'POST', body: {minutes: wanted(), note: note.trim() || null}})}>Start check-in timer</button></p>
    {err && <p className="err">{err}</p>}
  </section>;

  const left = due - now, late = left <= 0;
  const state = c.alerted ? 'alerted' : late ? 'late' : 'running';
  return <section className={`card checkin checkin-${state}`} aria-live="polite">
    <h2>Check-in timer</h2>
    <p className="checkin-due">{c.note && <span className="checkin-note">{c.note}</span>}
      Check in by <b>{clock(c.due_at)}</b></p>
    <p className="checkin-left">{{
      running: `${span(left)} left.`,
      late: `You're ${span(left)} late. Tap I'm safe now, or the safety team is alerted at ${clock(c.alert_at)}.`,
      alerted: "The safety team has been alerted. Tap I'm safe if you're OK.",
    }[state]}</p>
    <p className="actions">
      <button className="safe" disabled={busy} onClick={() => call('/safe', {method: 'POST'})}>I'm safe</button>
      <button className="ghost" disabled={busy} onClick={() => call('/extend', {method: 'POST', body: {minutes: 30}})}>Add 30 min</button>
      <button className="ghost" disabled={busy} onClick={() => call('', {method: 'DELETE'})}>Cancel timer</button></p>
    {err && <p className="err">{err}</p>}
    <p className="muted small">Only tapping I'm safe counts. Your phone sending its location doesn't, because someone else could be holding it.</p>
  </section>;
}

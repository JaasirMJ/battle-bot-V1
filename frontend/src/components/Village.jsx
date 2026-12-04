import React, { useEffect, useState } from 'react'
import { api } from '../api.js'

const fmt = (iso) => (iso ? new Date(iso).toLocaleString() : 'idle')

export default function Village({ result, onRun }) {
  const [timers, setTimers] = useState([])
  const [profile, setProfile] = useState(null)
  const [alerts, setAlerts] = useState([])
  const [t, setT] = useState({ kind: 'builder', slot: 'Builder 1', what: '', hours_left: '' })
  const [w, setW] = useState({ name: '', category: 'defense', slot_type: 'builder', to_level: '', cost: '', resource: 'gold', time_hours: '' })
  const [res, setRes] = useState({})

  const load = () => {
    api.get('/api/timers').then(setTimers)
    api.get('/api/profile').then((p) => { setProfile(p); setRes(p.resources || {}) })
    api.get('/api/alerts/all').then(setAlerts)
  }
  useEffect(() => { load() }, [result])

  const addTimer = async (e) => {
    e.preventDefault()
    await api.post('/api/timers', { ...t, hours_left: t.hours_left === '' ? null : Number(t.hours_left) })
    setT({ ...t, what: '', hours_left: '' }); load()
  }
  const remind = (row) => api.post('/api/chat', { text: `remind me when the ${row.kind === 'lab' ? 'lab' : row.slot} finishes` }).then(load)
  const lock = (row) => api.post('/api/override', { action: row.locked ? 'unlock_builder' : 'lock_builder', detail: { slot: row.slot } }).then(load)
  const saveProfile = (patch) => api.put('/api/profile', patch).then(setProfile)
  const num = (v) => (v === '' || v == null ? null : Number(v))
  const addWish = async (e) => {
    e.preventDefault()
    const item = { name: w.name, category: w.category, slot_type: w.slot_type, to_level: num(w.to_level),
      cost: num(w.cost), resource: w.resource, time_hours: num(w.time_hours) }
    Object.keys(item).forEach((k) => item[k] == null && delete item[k])
    await saveProfile({ wishlist: [...(profile.wishlist || []), item] })
    setW({ ...w, name: '', to_level: '', cost: '', time_hours: '' })
  }
  const delWish = (i) => saveProfile({ wishlist: profile.wishlist.filter((_, j) => j !== i) })

  if (!profile) return null
  const v = result?.village
  const war = profile.war_start ? new Date(profile.war_start) : null

  return (
    <div className="village">
      <div className="row">
        <button className="primary" onClick={onRun}>Run village check</button>
        <label>Builders <input type="number" min="1" max="9" defaultValue={profile.builders ?? ''} onBlur={(e) => saveProfile({ builders: num(e.target.value) })} /></label>
        <label>Next war start <input type="datetime-local" defaultValue={profile.war_start ? profile.war_start.slice(0, 16) : ''}
          onBlur={(e) => e.target.value && saveProfile({ war_start: new Date(e.target.value).toISOString() })} />
          <span className="small">{profile.war_source ? `source: ${profile.war_source}` : ''}</span></label>
      </div>

      {v && (
        <div className={'card ' + (result.approved ? 'approved' : 'rejected')}>
          <div className="card-title">Upgrade plan {result.approved ? '· approved' : '· flagged by Chief Reviewer'}</div>
          <p>{v.explanation}</p>
          <p>Idle: {v.idle_slots.join(', ') || 'nothing'}</p>
          <ul>{v.assignments.map((a, i) => <li key={i}><b>{a.slot}</b>: {a.upgrade} <span className="small">
            {a.cost != null ? `${a.cost.toLocaleString()} ${a.resource}` : 'cost not in data table'} ·
            {a.time_hours != null ? ` ${a.time_hours}h` : ' time unknown'} · source {a.data_source}</span></li>)}</ul>
          {v.storage_warnings.map((s, i) => <p key={i} className="warn-text">⚠ {s}</p>)}
          {result.missing_info?.length > 0 && <p className="small">Still missing: {result.missing_info.join(', ')}</p>}
        </div>
      )}

      <h4>Hero downtime vs war</h4>
      <Timeline timers={timers.filter((x) => x.kind === 'hero')} extra={v?.hero_timeline || []} war={war} />

      <h4>Timers</h4>
      <table>
        <thead><tr><th>Slot</th><th>Upgrading</th><th>Finishes</th><th>Source</th><th></th></tr></thead>
        <tbody>{timers.map((r) => (
          <tr key={r.id} className={r.locked ? 'locked' : ''}>
            <td>{r.slot}</td><td>{r.what}</td><td>{fmt(r.finishes_at)}</td><td>{r.source}</td>
            <td>
              {r.finishes_at && <button onClick={() => remind(r)} disabled={r.remind}>{r.remind ? 'reminder on' : 'remind me'}</button>}
              {r.kind === 'builder' && <button onClick={() => lock(r)}>{r.locked ? 'unlock' : 'lock'}</button>}
              <button onClick={() => api.del(`/api/timers/${r.id}`).then(load)}>✕</button>
            </td>
          </tr>))}
        </tbody>
      </table>
      <form className="row" onSubmit={addTimer}>
        <select value={t.kind} onChange={(e) => setT({ ...t, kind: e.target.value })}>
          {['builder', 'lab', 'hero', 'pet', 'other'].map((k) => <option key={k}>{k}</option>)}</select>
        <input placeholder="slot (Builder 2 / Lab / Archer Queen)" value={t.slot} onChange={(e) => setT({ ...t, slot: e.target.value })} />
        <input placeholder="what" value={t.what} onChange={(e) => setT({ ...t, what: e.target.value })} />
        <input placeholder="hours left (empty = idle)" value={t.hours_left} onChange={(e) => setT({ ...t, hours_left: e.target.value })} />
        <button>Add timer</button>
      </form>
      <p className="small">Or upload a builder / lab screenshot in the chat (choose “Builder / lab screen”).</p>

      <h4>Resources <span className="small">(manual or from screenshot)</span></h4>
      <div className="row">
        {['gold', 'elixir', 'dark_elixir'].map((k) => (
          <span key={k} className="resbox">{k.replace('_', ' ')}
            <input placeholder="now" value={res[k] ?? ''} onChange={(e) => setRes({ ...res, [k]: num(e.target.value) })} />
            <input placeholder="cap" value={res[k + '_cap'] ?? ''} onChange={(e) => setRes({ ...res, [k + '_cap']: num(e.target.value) })} />
          </span>))}
        <button onClick={() => saveProfile({ resources: res })}>Save resources</button>
      </div>

      <h4>Upgrade wishlist <span className="small">(the scheduler fills idle builders/lab from this, by priority)</span></h4>
      <ul>{(profile.wishlist || []).map((x, i) => <li key={i}>{x.name}{x.to_level ? ` → ${x.to_level}` : ''} · {x.category} · {x.slot_type || 'builder'}
        {x.cost != null && ` · ${x.cost} ${x.resource}`}{x.time_hours != null && ` · ${x.time_hours}h`} <button onClick={() => delWish(i)}>✕</button></li>)}</ul>
      <form className="row" onSubmit={addWish}>
        <input required placeholder="item (e.g. Archer Queen)" value={w.name} onChange={(e) => setW({ ...w, name: e.target.value })} />
        <select value={w.slot_type} onChange={(e) => setW({ ...w, slot_type: e.target.value, category: e.target.value === 'lab' ? 'main_attack_troops' : 'defense' })}>
          <option value="builder">builder</option><option value="lab">lab</option></select>
        <select value={w.category} onChange={(e) => setW({ ...w, category: e.target.value })}>
          {(w.slot_type === 'lab' ? ['main_attack_troops', 'spells', 'other_troops', 'siege'] : ['hero', 'defense', 'army_building', 'resource', 'wall']).map((c) => <option key={c}>{c}</option>)}</select>
        <input placeholder="to level" value={w.to_level} onChange={(e) => setW({ ...w, to_level: e.target.value })} />
        <input placeholder="cost (from game)" value={w.cost} onChange={(e) => setW({ ...w, cost: e.target.value })} />
        <select value={w.resource} onChange={(e) => setW({ ...w, resource: e.target.value })}>
          {['gold', 'elixir', 'dark_elixir'].map((c) => <option key={c}>{c}</option>)}</select>
        <input placeholder="time hours (from game)" value={w.time_hours} onChange={(e) => setW({ ...w, time_hours: e.target.value })} />
        <button>Add</button>
      </form>

      <h4>Recent alerts</h4>
      <ul className="small">{alerts.map((a) => <li key={a.id}>{fmt(a.created_at)} — {a.text}</li>)}</ul>
    </div>
  )
}

function Timeline({ timers, extra, war }) {
  const items = [
    ...timers.filter((x) => x.finishes_at).map((x) => ({ hero: x.slot, end: new Date(x.finishes_at), note: 'upgrading' })),
    ...extra.filter((h) => h.busy_until).map((h) => ({ hero: h.hero + ' (proposed)', end: new Date(h.busy_until), note: h.detail })),
  ]
  if (!items.length) return <p className="small">No hero upgrades running or proposed.</p>
  const now = Date.now()
  const max = Math.max(...items.map((i) => i.end.getTime()), war ? war.getTime() : 0) + 3600e3
  const pct = (t) => `${Math.max(0, Math.min(100, ((t - now) / (max - now)) * 100))}%`
  return (
    <div className="timeline">
      {war && <p className="small">Dashed line = war start ({war.toLocaleString()}). Red = still upgrading when war starts.</p>}
      {items.map((i, k) => {
        const clash = war && i.end > war
        return <div key={k} className="tl-row"><span className="tl-name">{i.hero}</span>
          <div className="tl-track"><div className={'tl-bar ' + (clash ? 'clash' : '')} style={{ width: pct(i.end.getTime()) }} title={i.note} />
            {war && <div className="warline" style={{ left: pct(war.getTime()) }} />}</div></div>
      })}
    </div>
  )
}

import React, { useEffect, useState } from 'react'
import { api } from '../api.js'

export default function Profile() {
  const [p, setP] = useState(null)
  const [rules, setRules] = useState([])
  const [rule, setRule] = useState('')
  const [runs, setRuns] = useState([])
  const [msg, setMsg] = useState('')
  const load = () => {
    api.get('/api/profile').then(setP)
    api.get('/api/rules').then(setRules)
    api.get('/api/runs').then(setRuns)
  }
  useEffect(() => { load() }, [])
  if (!p) return null
  const num = (v) => (v === '' ? null : Number(v))
  const save = (patch) => api.put('/api/profile', patch).then((x) => { setP(x); setMsg('Saved') }).catch((e) => setMsg(e.message))
  const sync = () => api.post('/api/profile/sync').then((r) => { setP(r.profile); setMsg('Synced from Supercell API') }).catch((e) => setMsg(e.message))

  return (
    <div className="profile">
      <div className="card">
        <div className="card-title">Player (shared by Battle, Village and Base Monitor)</div>
        <div className="grid">
          <label>Player tag <input defaultValue={p.player_tag || ''} onBlur={(e) => save({ player_tag: e.target.value })} placeholder="#ABC123" /></label>
          <label>Clan tag <input defaultValue={p.clan_tag || ''} onBlur={(e) => save({ clan_tag: e.target.value })} placeholder="#CLAN" /></label>
          <label>Town Hall <input type="number" defaultValue={p.town_hall_level ?? ''} onBlur={(e) => save({ town_hall_level: num(e.target.value) })} />
            <span className="small">source: {p.town_hall_source || '—'}</span></label>
          <label>Goal <select value={p.goal || ''} onChange={(e) => save({ goal: e.target.value })}>
            <option value="">(not set)</option><option value="multiplayer">multiplayer attacks</option><option value="war">war attacks</option><option value="both">both</option></select></label>
          <label>Troop capacity override <input type="number" defaultValue={p.army_capacity ?? ''} onBlur={(e) => save({ army_capacity: num(e.target.value) })} placeholder="if camps not maxed" /></label>
          <label>Spell capacity override <input type="number" defaultValue={p.spell_capacity ?? ''} onBlur={(e) => save({ spell_capacity: num(e.target.value) })} placeholder="needed for TH17+" /></label>
        </div>
        <button className="primary" onClick={sync}>Sync from Supercell API</button>
        {p.unlocked && <p className="small">API: {Object.keys(p.unlocked.troops || {}).length} troops, {Object.keys(p.unlocked.spells || {}).length} spells, {Object.keys(p.unlocked.heroes || {}).length} heroes · war start {p.war_start || '—'} ({p.war_source || '—'})</p>}
      </div>

      <div className="card">
        <div className="card-title">Cost limits (per run)</div>
        <div className="row">
          <label>Time budget (s) <input type="number" defaultValue={p.budget.seconds} onBlur={(e) => save({ budget: { ...p.budget, seconds: Number(e.target.value) } })} /></label>
          <label>Token budget <input type="number" defaultValue={p.budget.tokens} onBlur={(e) => save({ budget: { ...p.budget, tokens: Number(e.target.value) } })} /></label>
          <span className="small">Revision loops are capped at 2. When a budget is hit the bot stops and asks.</span>
        </div>
      </div>

      <div className="card">
        <div className="card-title">Your rules (the Chief Reviewer checks these)</div>
        <ul>{rules.map((r) => <li key={r.id}>{r.text} <span className="pill">{r.kind}</span> <button onClick={() => api.del(`/api/rules/${r.id}`).then(load)}>✕</button></li>)}</ul>
        <form className="row" onSubmit={(e) => { e.preventDefault(); api.post('/api/rules', { text: rule }).then(() => { setRule(''); load() }) }}>
          <input value={rule} onChange={(e) => setRule(e.target.value)} placeholder='e.g. "keep my Queen available for war"' />
          <button>Add rule</button>
        </form>
      </div>
      {msg && <p className="note">{msg}</p>}

      <h4>Past runs (memory)</h4>
      <table><thead><tr><th>#</th><th>Mode</th><th>When</th><th>Status</th><th>TH</th><th>Time</th><th>Tokens</th><th>Result</th></tr></thead>
        <tbody>{runs.map((r) => <tr key={r.id}><td>{r.id}{r.parent_run_id ? ` ↳${r.parent_run_id}` : ''}</td><td>{r.mode}</td><td>{new Date(r.created_at).toLocaleString()}</td>
          <td>{r.status}</td><td>{r.th_level ?? ''}</td><td>{Math.round(r.seconds)}s</td><td>{r.tokens}</td>
          <td>{r.outcome ? (() => { const o = JSON.parse(r.outcome); return `${o.stars}★ ${o.destruction_pct}%` })() : ''}</td></tr>)}</tbody>
      </table>
    </div>
  )
}

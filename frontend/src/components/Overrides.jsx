import React, { useEffect, useState } from 'react'
import { api } from '../api.js'

// Human override controls: reject a plan, edit the army, lock a builder, re-run the Critic. Every override is logged.
export default function Overrides({ runId, result, onSend, onResult }) {
  const [log, setLog] = useState([])
  const [army, setArmy] = useState('')
  const [slot, setSlot] = useState('Builder 1')
  const [outcome, setOutcome] = useState({ stars: 2, destruction_pct: 80 })
  const [msg, setMsg] = useState('')
  const load = () => api.get('/api/overrides').then(setLog)
  useEffect(() => {
    load()
    api.get('/api/profile').then((p) => p.army && setArmy(JSON.stringify({ troops: p.army.troops, spells: p.army.spells, heroes: p.army.heroes, siege: p.army.siege }, null, 1)))
  }, [runId])

  const act = async (fn) => { setMsg(''); try { await fn() } catch (e) { setMsg(e.message) } load() }

  return (
    <div className="overrides">
      <div className="card">
        <div className="card-title">Current plan {runId ? `#${runId}` : '(none)'}</div>
        <div className="row">
          <button disabled={!runId} onClick={() => act(async () => onResult(await api.post('/api/override', { action: 'reject_plan', run_id: runId })))}>Reject plan</button>
          <button disabled={!runId} onClick={() => act(() => onSend('Re-run Critic'))}>Re-run Critic</button>
          {['left', 'right', 'top', 'bottom'].map((s) => <button key={s} disabled={!runId} onClick={() => onSend(`enter from the ${s} instead`)}>Enter {s}</button>)}
        </div>
        {result?.plan && (
          <div className="row">
            <span>After you play it, record the result (memory):</span>
            <input type="number" min="0" max="3" value={outcome.stars} onChange={(e) => setOutcome({ ...outcome, stars: Number(e.target.value) })} />★
            <input type="number" min="0" max="100" value={outcome.destruction_pct} onChange={(e) => setOutcome({ ...outcome, destruction_pct: Number(e.target.value) })} />%
            <button onClick={() => act(async () => { await api.post(`/api/runs/${runId}/outcome`, outcome); setMsg('Saved. Next time on a similar base the bot will show this.') })}>Save result</button>
          </div>
        )}
      </div>

      <div className="card">
        <div className="card-title">Edit army (re-validated by code)</div>
        <textarea rows="6" value={army} onChange={(e) => setArmy(e.target.value)} />
        <button onClick={() => act(async () => {
          const r = await api.post('/api/override', { action: 'edit_army', run_id: runId, detail: JSON.parse(army) })
          setMsg('Army Validator: ' + (r.validator.passed ? 'passed' : 'not passed — ' + [...r.validator.checks.filter((c) => !c.passed).map((c) => c.detail), ...r.validator.cannot_confirm].join('; ')))
        })}>Save army</button>
      </div>

      <div className="card">
        <div className="card-title">Lock a builder (the scheduler will skip it)</div>
        <div className="row">
          <input value={slot} onChange={(e) => setSlot(e.target.value)} />
          <button onClick={() => act(() => api.post('/api/override', { action: 'lock_builder', detail: { slot } }))}>Lock</button>
          <button onClick={() => act(() => api.post('/api/override', { action: 'unlock_builder', detail: { slot } }))}>Unlock</button>
        </div>
      </div>
      {msg && <p className="note">{msg}</p>}

      <h4>Override log</h4>
      <table><thead><tr><th>When</th><th>Run</th><th>Action</th><th>Detail</th></tr></thead>
        <tbody>{log.map((o) => <tr key={o.id}><td>{new Date(o.created_at).toLocaleString()}</td><td>{o.run_id ?? '—'}</td><td>{o.action}</td><td className="small">{o.detail}</td></tr>)}</tbody>
      </table>
    </div>
  )
}

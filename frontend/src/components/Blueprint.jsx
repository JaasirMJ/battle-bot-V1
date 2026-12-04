import React, { useState } from 'react'
import { api } from '../api.js'

// Annotated base map: confirmed and estimated buildings in different colors,
// plus entry, funnel and spell points from the approved plan.
export default function Blueprint({ view }) {
  const { uploadId, baseMap, overlay, highlight, result } = view
  const [show, setShow] = useState({ buildings: true, plan: true })
  const [H, setH] = useState(1000) // svg height in units; width is always 1000
  if (!uploadId) return <div className="empty">Upload an enemy base screenshot to see the base map here.</div>
  const hl = new Set(highlight || [])
  const targets = new Set((overlay?.targets || []).map((t) => t.id))
  const bs = baseMap?.buildings || []
  const conf = bs.filter((b) => b.status === 'confirmed').length

  return (
    <div className="blueprint">
      <div className="bp-head">
        {baseMap && <span>{bs.length} buildings · <b className="c-conf">{conf} confirmed</b> · <b className="c-est">{bs.length - conf} estimated</b>
          {baseMap.town_hall_level ? ` · TH${baseMap.town_hall_level} (${baseMap.town_hall_source})` : ' · TH not confirmed'}</span>}
        <label><input type="checkbox" checked={show.buildings} onChange={(e) => setShow({ ...show, buildings: e.target.checked })} /> buildings</label>
        <label><input type="checkbox" checked={show.plan} onChange={(e) => setShow({ ...show, plan: e.target.checked })} /> plan</label>
      </div>
      <div className="bp-stage">
        <img src={api.imageUrl(uploadId)} alt="base" onLoad={(e) => setH(1000 * e.target.naturalHeight / e.target.naturalWidth)} />
        <svg viewBox={`0 0 1000 ${H}`} preserveAspectRatio="none">
          {show.buildings && bs.map((b) => {
            const w = Math.max(b.w * 1000, 22), h = Math.max(b.h * H, 22)
            const cls = ['bld', b.status, hl.has(b.id) ? 'hl' : '', targets.has(b.id) ? 'tgt' : ''].join(' ')
            return (
              <g key={b.id} className={cls}>
                <rect x={b.x * 1000 - w / 2} y={b.y * H - h / 2} width={w} height={h} rx="4" />
                {(hl.has(b.id) || targets.has(b.id)) && <text x={b.x * 1000} y={b.y * H - h / 2 - 6}>{b.type}{b.level ? ` ${b.level}` : ''}</text>}
                <title>{`${b.id} · ${b.status} · conf ${b.confidence}`}</title>
              </g>
            )
          })}
          {show.plan && overlay && (
            <g>
              {overlay.funnel.map((p, i) => (
                <g key={'f' + i} className="funnel"><circle cx={p.x * 1000} cy={p.y * H} r="14" /><text x={p.x * 1000} y={p.y * H + 30}>{p.label || 'funnel'}</text></g>
              ))}
              <g className="entry">
                <circle cx={overlay.entry.x * 1000} cy={overlay.entry.y * H} r="20" />
                <text x={overlay.entry.x * 1000} y={overlay.entry.y * H - 28}>ENTRY</text>
              </g>
              {overlay.spells.map((s, i) => (
                <g key={'s' + i} className={'spell s-' + s.spell.toLowerCase().replace(/\s/g, '')}>
                  <circle cx={s.x * 1000} cy={s.y * H} r="40" />
                  <text x={s.x * 1000} y={s.y * H + 5}>{s.spell}</text>
                </g>
              ))}
            </g>
          )}
        </svg>
      </div>
      <div className="legend">
        <span className="lg conf">confirmed</span><span className="lg est">estimated</span>
        <span className="lg tgt">target</span><span className="lg entry">entry</span><span className="lg funnel">funnel</span><span className="lg spell">spell</span>
      </div>
      {result?.plan && <PlanCard r={result} />}
      {result?.mode === 'base_monitor' && <MonitorCard r={result} />}
    </div>
  )
}

function PlanCard({ r }) {
  const p = r.plan
  return (
    <div className={'card ' + (r.approved ? 'approved' : 'rejected')}>
      <div className="card-title">
        {r.approved ? 'RECOMMENDED · approved by Chief Reviewer' : 'REJECTED by Chief Reviewer'}
        {r.fast_path && <span className="pill warn">fast path</span>}
      </div>
      <p><b>{p.style}</b> · enter from the <b>{p.entry_side}</b> · goal: {p.goal} · confidence {r.plan_confidence}</p>
      <ol>{p.deploy_order.map((d) => <li key={d.order}><b>{d.what}</b> — {d.where}{d.why ? ` (${d.why})` : ''}</li>)}</ol>
      {p.hero_timing && <p>Heroes: {p.hero_timing}</p>}
      <p className="risks"><b>Risks:</b> {p.risks.join(' · ')}</p>
      {r.changes?.length > 0 && <p><b>What changed:</b> {r.changes.join(' · ')}</p>}
      {r.memory && <p className="mem">🧠 {r.memory.text}</p>}
      <details><summary>Checks</summary>
        <ul>{r.chief.rule_checks.map((c, i) => <li key={i} className={c.passed ? 'pass' : 'fail'}>{c.passed ? '✓' : '✗'} {c.rule} — {c.detail}</li>)}</ul>
        <p>Army: {r.validator.troop_housing_used}/{r.validator.troop_capacity ?? '?'} troops, {r.validator.spell_housing_used}/{r.validator.spell_capacity ?? '?'} spells ({r.validator.capacity_source})</p>
        {r.missing_info?.length > 0 && <p>Missing info: {r.missing_info.join('; ')}</p>}
      </details>
      <p className="budget">⏱ {r.budget.seconds}s · {r.budget.tokens} tokens · {r.budget.model_calls} model calls · Critic passes: {r.critic_passes}</p>
    </div>
  )
}

function MonitorCard({ r }) {
  return (
    <div className="card">
      <div className="card-title">Defense review — {r.label}</div>
      <ol>{r.attack_paths.map((p, i) => <li key={i}>From the <b>{p.entry_side}</b>: {p.reason}</li>)}</ol>
      {r.weak_spots?.length > 0 && <p>Weak spots: {r.weak_spots.join(' · ')}</p>}
      <p><b>Suggested {r.fix.kind}:</b> {r.fix.change}</p>
    </div>
  )
}

import React from 'react'

// Each agent's actual structured output — not invented reasoning.
export default function AgentLog({ logs }) {
  if (!logs.items?.length) return <div className="empty">Run a plan to see each agent's structured output here.</div>
  return (
    <div className="agentlog">
      <div className="bp-head">Run #{logs.runId} {logs.live && <span className="pill warn">live</span>}</div>
      {logs.items.map((l) => {
        const o = l.output || {}
        return (
          <details key={l.seq} open={l.agent.startsWith('chief')}>
            <summary>
              <b>{l.seq}. {l.agent}</b>
              {typeof o.confidence === 'number' && <span className="pill">conf {o.confidence}</span>}
              {l.seconds > 0 && <span className="pill">{l.seconds}s</span>}
              {l.tokens > 0 && <span className="pill">{l.tokens} tok</span>}
              {o.result?.verdict && <span className={'pill ' + (o.result.verdict === 'approve' ? 'ok' : 'bad')}>{o.result.verdict}</span>}
              {typeof o.result?.approved === 'boolean' && <span className={'pill ' + (o.result.approved ? 'ok' : 'bad')}>{o.result.approved ? 'approved' : 'rejected'}</span>}
              {typeof o.result?.passed === 'boolean' && <span className={'pill ' + (o.result.passed ? 'ok' : 'bad')}>{o.result.passed ? 'passed' : 'failed'}</span>}
            </summary>
            {o.assumptions?.length > 0 && <p className="small">Assumptions: {o.assumptions.join('; ')}</p>}
            {o.missing_info?.length > 0 && <p className="small">Missing: {o.missing_info.join('; ')}</p>}
            <pre>{JSON.stringify(o.result ?? o, null, 2)}</pre>
          </details>
        )
      })}
    </div>
  )
}

import React, { useEffect, useRef, useState } from 'react'

const PURPOSES = [
  ['enemy_base', 'Enemy base'],
  ['own_base', 'My base'],
  ['village', 'Builder / lab screen'],
  ['defense_log', 'Defense log'],
  ['replay', 'Replay video'],
]
const QUICK = ['Plan attack', 'Plan attack fast', 'Village check', 'Review my defense', 'What is idle right now?']

export default function Chat({ messages, busy, onSend, onUpload, liveLogs }) {
  const [text, setText] = useState('')
  const [purpose, setPurpose] = useState('enemy_base')
  const fileRef = useRef()
  const endRef = useRef()
  useEffect(() => { endRef.current?.scrollIntoView({ behavior: 'smooth' }) }, [messages, liveLogs])

  const submit = (e) => {
    e.preventDefault()
    if (!text.trim() || busy) return
    onSend(text.trim())
    setText('')
  }

  return (
    <div className="chat">
      <div className="msgs">
        {messages.length === 0 && (
          <div className="hint">
            <p>Start like this:</p>
            <ol>
              <li>“I am TH13” (or connect your player tag in Profile)</li>
              <li>“my army is 10 Electro Dragons, 4 heroes, 3 Rage, 3 Freeze”</li>
              <li>Upload an enemy base screenshot, then tap <b>Plan attack</b></li>
            </ol>
          </div>
        )}
        {messages.map((m, i) => (
          <div key={i} className={'msg ' + m.role}>
            <div className="bubble">{m.text}</div>
            {m.buttons?.length > 0 && (
              <div className="btns">
                {m.buttons.map((b) => <button key={b} disabled={busy} onClick={() => onSend(b)}>{b}</button>)}
              </div>
            )}
          </div>
        ))}
        {busy && (
          <div className="msg bot">
            <div className="bubble working">
              Working…
              {liveLogs.map((l) => <div key={l.seq} className="step">✓ {l.agent} {l.seconds ? `(${l.seconds}s)` : ''}</div>)}
            </div>
          </div>
        )}
        <div ref={endRef} />
      </div>
      <div className="quick">
        {QUICK.map((q) => <button key={q} disabled={busy} onClick={() => onSend(q)}>{q}</button>)}
      </div>
      <div className="uploadbar">
        <select value={purpose} onChange={(e) => setPurpose(e.target.value)}>
          {PURPOSES.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
        </select>
        <button disabled={busy} onClick={() => fileRef.current.click()}>Upload screenshot / video</button>
        <input ref={fileRef} type="file" accept="image/*,video/*" hidden
          onChange={(e) => { if (e.target.files[0]) onUpload(e.target.files[0], purpose); e.target.value = '' }} />
      </div>
      <form className="input" onSubmit={submit}>
        <input value={text} onChange={(e) => setText(e.target.value)} placeholder='e.g. "where are the Air Defenses?" or "enter from the left instead"' />
        <button disabled={busy || !text.trim()}>Send</button>
      </form>
    </div>
  )
}

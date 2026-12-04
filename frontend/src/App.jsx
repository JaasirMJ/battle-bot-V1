import React, { useCallback, useEffect, useRef, useState } from 'react'
import { api } from './api.js'
import Chat from './components/Chat.jsx'
import Blueprint from './components/Blueprint.jsx'
import AgentLog from './components/AgentLog.jsx'
import Village from './components/Village.jsx'
import Profile from './components/Profile.jsx'
import Overrides from './components/Overrides.jsx'

const TABS = ['Blueprint', 'Agent log', 'Village', 'Overrides', 'Profile & rules']

export default function App() {
  const [messages, setMessages] = useState([])
  const [busy, setBusy] = useState(false)
  const [tab, setTab] = useState('Blueprint')
  const [health, setHealth] = useState(null)
  const [view, setView] = useState({ uploadId: null, baseMap: null, overlay: null, highlight: [], result: null })
  const [logs, setLogs] = useState({ runId: null, items: [], live: false })
  const [village, setVillage] = useState(null)
  const liveTimer = useRef(null)

  useEffect(() => {
    api.get('/api/health').then(setHealth).catch(() => setHealth({ error: true }))
    api.get('/api/chat/history').then((rows) =>
      setMessages(rows.map((r) => ({ role: r.role, text: r.text, payload: r.payload }))),
    ).catch(() => {})
    api.get('/api/uploads/latest').then((u) => u.enemy_base && setView((v) => ({ ...v, uploadId: u.enemy_base.id }))).catch(() => {})
    if ('Notification' in window && Notification.permission === 'default') Notification.requestPermission()
    const t = setInterval(() => {
      api.get('/api/alerts').then((alerts) => alerts.forEach((a) => {
        setMessages((m) => [...m, { role: 'alert', text: a.text }])
        if ('Notification' in window && Notification.permission === 'granted') new Notification('Battle Bot', { body: a.text })
      })).catch(() => {})
    }, 30000)
    return () => clearInterval(t)
  }, [])

  // live log of each agent's structured output while a run is going
  const startLive = () => {
    clearInterval(liveTimer.current)
    liveTimer.current = setInterval(() => {
      api.get('/api/runs/active').then((r) => {
        if (r.run) setLogs({ runId: r.run.id, items: r.logs, live: true })
      }).catch(() => {})
    }, 1200)
  }
  const stopLive = () => clearInterval(liveTimer.current)

  const absorb = useCallback(async (res) => {
    const p = res.payload || {}
    setMessages((m) => [...m, { role: 'bot', text: res.reply, payload: p, buttons: res.buttons, kind: res.kind }])
    if (res.kind === 'scout' || res.kind === 'battle' || res.kind === 'base_monitor') {
      setView((v) => ({
        ...v,
        uploadId: res.upload_id || v.uploadId,
        baseMap: p.base_map || v.baseMap,
        overlay: p.overlay || null,
        highlight: [],
        result: p,
      }))
      if (res.kind !== 'scout') setTab('Blueprint')
    }
    if (res.kind === 'highlight') {
      setView((v) => ({ ...v, baseMap: p.base_map, highlight: p.highlight }))
      setTab('Blueprint')
    }
    if (res.kind === 'agent_log') {
      setLogs({ runId: p.run_id, items: p.logs, live: false })
      setTab('Agent log')
    }
    if (res.kind === 'village') { setVillage(p); setTab('Village') }
    if (p.run_id && res.kind !== 'agent_log') {
      const d = await api.get(`/api/runs/${p.run_id}`).catch(() => null)
      if (d) setLogs({ runId: p.run_id, items: d.logs, live: false })
    }
  }, [])

  const send = async (text, mode) => {
    setMessages((m) => [...m, { role: 'user', text }])
    setBusy(true); startLive()
    try { await absorb(await api.post('/api/chat', { text, mode })) }
    catch (e) { setMessages((m) => [...m, { role: 'error', text: e.message }]) }
    finally { setBusy(false); stopLive() }
  }

  const upload = async (file, purpose) => {
    setMessages((m) => [...m, { role: 'user', text: `[uploaded ${purpose.replace('_', ' ')}: ${file.name}]` }])
    setBusy(true); startLive()
    try {
      const res = await api.upload(file, purpose)
      if (purpose === 'enemy_base' || purpose === 'own_base') setView((v) => ({ ...v, uploadId: res.upload_id, baseMap: null, overlay: null, highlight: [] }))
      await absorb(res)
    } catch (e) { setMessages((m) => [...m, { role: 'error', text: e.message }]) }
    finally { setBusy(false); stopLive() }
  }

  const model = health?.model
  return (
    <div className="app">
      <header>
        <div className="brand">⚔️ Battle Strategy Bot <span className="sub">advisor only — you play every move by hand</span></div>
        <div className="status">
          {health?.error && <span className="pill bad">backend offline</span>}
          {model && <span className={'pill ' + (model.ollama && model.model_pulled ? 'ok' : 'bad')}>
            {model.ollama ? (model.model_pulled ? `Ollama · ${model.model}` : `run: ollama pull ${model.model}`) : 'Ollama offline'}
          </span>}
          {health && !health.error && <span className={'pill ' + (health.supercell_api_key ? 'ok' : 'warn')}>
            Supercell API {health.supercell_api_key ? 'key set' : 'no key'}</span>}
          {health?.game_data_version && <span className="pill">data {health.game_data_version}</span>}
        </div>
      </header>
      <main>
        <section className="left">
          <Chat messages={messages} busy={busy} onSend={send} onUpload={upload} liveLogs={logs.live ? logs.items : []} />
        </section>
        <section className="right">
          <nav className="tabs">
            {TABS.map((t) => <button key={t} className={t === tab ? 'on' : ''} onClick={() => setTab(t)}>{t}</button>)}
          </nav>
          <div className="panel">
            {tab === 'Blueprint' && <Blueprint view={view} />}
            {tab === 'Agent log' && <AgentLog logs={logs} />}
            {tab === 'Village' && <Village result={village} onRun={() => send('Village check')} />}
            {tab === 'Overrides' && <Overrides runId={view.result?.run_id} result={view.result} onSend={send} onResult={absorb} />}
            {tab === 'Profile & rules' && <Profile />}
          </div>
        </section>
      </main>
    </div>
  )
}

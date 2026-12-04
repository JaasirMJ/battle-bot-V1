const BASE = import.meta.env.VITE_API_URL || ''

async function req(method, path, body, isForm) {
  const opts = { method, headers: {} }
  if (body !== undefined) {
    if (isForm) opts.body = body
    else {
      opts.headers['Content-Type'] = 'application/json'
      opts.body = JSON.stringify(body)
    }
  }
  const r = await fetch(BASE + path, opts)
  const data = await r.json().catch(() => ({}))
  if (!r.ok) throw new Error(data.detail || data.error || `HTTP ${r.status}`)
  return data
}

export const api = {
  get: (p) => req('GET', p),
  post: (p, b) => req('POST', p, b ?? {}),
  put: (p, b) => req('PUT', p, b),
  del: (p) => req('DELETE', p),
  upload: (file, purpose) => {
    const f = new FormData()
    f.append('file', file)
    f.append('purpose', purpose)
    return req('POST', '/api/upload', f, true)
  },
  imageUrl: (id) => `${BASE}/api/uploads/${id}/image`,
}

import { useEffect } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { API, opsToken } from './api'

/** Live updates: any ops event invalidates the cached lists / the open conversation. */
export function useOpsStream() {
  const qc = useQueryClient()
  useEffect(() => {
    let es: EventSource | null = null
    let timer: number | undefined
    let pending = false
    const flush = () => { pending = false; qc.invalidateQueries({ queryKey: ['convs'] }); qc.invalidateQueries({ queryKey: ['conv'] }); qc.invalidateQueries({ queryKey: ['metrics'] }) }
    const connect = () => {
      const t = opsToken()
      es = new EventSource(`${API}/api/ops/stream${t ? `?token=${encodeURIComponent(t)}` : ''}`)
      es.addEventListener('update', () => {
        if (!pending) { pending = true; timer = window.setTimeout(flush, 400) }
      })
      es.onerror = () => { es?.close(); window.setTimeout(connect, 3000) }
    }
    connect()
    return () => { es?.close(); if (timer) clearTimeout(timer) }
  }, [qc])
}

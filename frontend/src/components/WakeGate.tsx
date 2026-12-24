import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react'
import { useLocation } from 'react-router-dom'
import { AnimatePresence, motion } from 'motion/react'
import { Check, Database, Loader2, RefreshCw, Server } from 'lucide-react'
import { API } from '@/api'
import { Aurora } from '@/components/fx'
import { Button } from '@/components/ui/button'
import { cn } from '@/lib/utils'

/**
 * The API runs on Render's free tier, which sleeps after ~15 idle minutes and takes 30-60 s to boot.
 * Hold the app until /healthz answers with the database reachable; show a wake screen only if that
 * takes longer than a moment, so a warm server never flashes it.
 */
const SHOW_AFTER_MS = 1200 // a warm API answers well before this
const RETRY_MS = 2500
const REQUEST_TIMEOUT_MS = 10000
const SLOW_AFTER_S = 90
const RECHECK_AFTER_HIDDEN_MS = 10 * 60 * 1000 // tab hidden this long: the API may have gone back to sleep

type Stage = 'server' | 'database' | 'ready'

async function probe(): Promise<Stage> {
  const ctl = new AbortController()
  const t = setTimeout(() => ctl.abort(), REQUEST_TIMEOUT_MS)
  try {
    const r = await fetch(`${API}/healthz?db=1`, { signal: ctl.signal, cache: 'no-store' })
    // while booting, Render's edge answers with an HTML 502/503 page
    if (!r.ok || !(r.headers.get('content-type') || '').includes('json')) return 'server'
    const d = await r.json()
    if (!d.ok) return 'server'
    return d.db === false ? 'database' : 'ready'
  } catch {
    return 'server'
  } finally {
    clearTimeout(t)
  }
}

export default function WakeGate({ children }: { children: ReactNode }) {
  const [everReady, setEverReady] = useState(false)
  const [stage, setStage] = useState<Stage>('server')
  const [visible, setVisible] = useState(false)
  const [startedAt, setStartedAt] = useState(() => Date.now())
  const [elapsed, setElapsed] = useState(0)
  const run = useRef(0)

  const check = useCallback(async () => {
    const id = ++run.current
    setStage('server')
    setStartedAt(Date.now())
    setElapsed(0)
    const show = setTimeout(() => run.current === id && setVisible(true), SHOW_AFTER_MS)
    for (;;) {
      const s = await probe()
      if (run.current !== id) return
      setStage(s)
      if (s === 'ready') break
      await new Promise(res => setTimeout(res, RETRY_MS))
      if (run.current !== id) return
    }
    clearTimeout(show)
    setEverReady(true)
    setVisible(false)
  }, [])

  useEffect(() => { check() }, [check])

  // after a long time in the background the free instance has likely slept again: re-check on return
  useEffect(() => {
    let hiddenAt = 0
    const onVis = () => {
      if (document.hidden) hiddenAt = Date.now()
      else if (hiddenAt && Date.now() - hiddenAt > RECHECK_AFTER_HIDDEN_MS) check()
    }
    document.addEventListener('visibilitychange', onVis)
    return () => document.removeEventListener('visibilitychange', onVis)
  }, [check])

  useEffect(() => {
    if (!visible) return
    const t = setInterval(() => setElapsed(Math.round((Date.now() - startedAt) / 1000)), 500)
    return () => clearInterval(t)
  }, [visible, startedAt])

  return (
    <>
      {everReady && children}
      <AnimatePresence>
        {visible && <WakeScreen key="wake" stage={stage} elapsed={elapsed} onRetry={check} overlay={everReady} />}
      </AnimatePresence>
    </>
  )
}

function WakeScreen({ stage, elapsed, onRetry, overlay }: { stage: Stage; elapsed: number; onRetry: () => void; overlay: boolean }) {
  const customer = useLocation().pathname.startsWith('/chat/')
  // eases toward 95% over ~70 s (a typical cold start), jumps to 100% when ready
  const pct = stage === 'ready' ? 100 : Math.min(95, Math.round(95 * (1 - Math.exp(-elapsed / 28))))
  const slow = elapsed >= SLOW_AFTER_S
  const steps: { key: Stage; label: string; icon: typeof Server }[] = [
    { key: 'server', label: customer ? 'Connecting' : 'Starting the API server', icon: Server },
    { key: 'database', label: customer ? 'Loading your chat' : 'Connecting to the database', icon: Database },
  ]
  const order: Stage[] = ['server', 'database', 'ready']

  return (
    <motion.div initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0, transition: { duration: 0.35 } }}
      role="status" aria-live="polite"
      className={cn('fixed inset-0 z-[100] grid place-items-center overflow-hidden bg-background px-4', overlay && 'bg-background/90 backdrop-blur-sm')}>
      <Aurora />
      <motion.div initial={{ y: 12, opacity: 0 }} animate={{ y: 0, opacity: 1 }} transition={{ delay: 0.05 }}
        className="relative w-full max-w-sm rounded-2xl border bg-card/80 p-6 shadow-xl backdrop-blur-md">
        <div className="relative mx-auto mb-5 grid size-14 place-items-center">
          <span className="absolute inset-0 animate-ping rounded-2xl bg-primary/20 [animation-duration:2s] motion-reduce:animate-none" />
          <div className="relative grid size-14 place-items-center rounded-2xl bg-gradient-to-br from-primary to-[oklch(0.5_0.2_285)] text-primary-foreground shadow-md ring-1 ring-white/20">
            <svg viewBox="0 0 24 24" className="size-6" fill="none" stroke="currentColor" strokeWidth="2.6" strokeLinecap="round" strokeLinejoin="round"><path d="M5 12.5l4.5 4.5L19 7.5" /></svg>
          </div>
        </div>
        <h1 className="text-center text-lg font-semibold tracking-tight">{customer ? 'Connecting…' : 'Waking up the server'}</h1>
        <p className="mt-1.5 text-center text-sm text-muted-foreground">
          {customer ? 'This can take up to a minute. Please keep this page open.'
            : 'This demo runs on a free server that sleeps when idle. It usually takes 30 to 60 seconds to start.'}
        </p>

        <div className="mt-5 h-1.5 overflow-hidden rounded-full bg-muted">
          <div className="h-full rounded-full bg-primary transition-[width] duration-500 ease-out" style={{ width: `${pct}%` }} />
        </div>
        <div className="mt-1.5 flex justify-between text-xs text-muted-foreground tabular"><span>{pct}%</span><span>{elapsed}s</span></div>

        <ul className="mt-4 space-y-2 text-sm">
          {steps.map(s => {
            const done = order.indexOf(stage) > order.indexOf(s.key)
            const active = stage === s.key
            return (
              <li key={s.key} className={cn('flex items-center gap-2.5', !done && !active && 'text-muted-foreground')}>
                <span className={cn('grid size-6 place-items-center rounded-full border', done && 'border-success/40 bg-success/10 text-success', active && 'border-primary/40 bg-primary/10 text-primary')}>
                  {done ? <Check className="size-3.5" /> : active ? <Loader2 className="size-3.5 animate-spin" /> : <s.icon className="size-3.5" />}
                </span>
                {s.label}
              </li>)
          })}
        </ul>

        {slow && (
          <div className="mt-5 space-y-3 rounded-xl border border-warning/40 bg-warning/10 p-3 text-sm">
            <p>{customer ? 'This is taking longer than usual.' : 'Taking longer than usual. The server may still be deploying, or the free instance hours may be used up.'}</p>
            <Button variant="outline" size="sm" className="w-full" onClick={onRetry}><RefreshCw data-icon="inline-start" />Try again</Button>
          </div>)}
      </motion.div>
    </motion.div>
  )
}

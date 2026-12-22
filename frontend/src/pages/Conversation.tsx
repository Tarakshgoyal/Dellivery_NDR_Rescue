import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Fragment, useEffect, useRef, useState, type ReactNode } from 'react'
import { Link, useParams } from 'react-router-dom'
import { AnimatePresence, motion } from 'motion/react'
import { toast } from 'sonner'
import {
  AlertTriangle, ArrowLeft, Bot, Check, CheckCheck, Copy, ExternalLink, FileWarning, Loader2, MapPin, NotebookPen, Package, PhoneCall,
  RefreshCw, Send, ShieldCheck, Sparkles, UserRound, Wallet,
} from 'lucide-react'
import { agentName, api, ApiError, DRIFT_LABEL, LANG_LABEL, REASON_LABEL } from '@/api'
import { Channel, ErrorState, OutcomeChip, Pill, Reason, Section, StatusBadge } from '@/components/domain'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Skeleton } from '@/components/ui/skeleton'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip'
import { cn } from '@/lib/utils'

type Detail = {
  conversation: any
  telegram?: { enabled: boolean; linked?: boolean; url?: string | null; linked_at?: string | null }
  ctx: any
  shipment: any
  messages: { id: number; direction: string; sender: string; text: string; lang: string; meta: any; at: string }[]
  timeline: { id: number; type: string; data: any; at: string }[]
  writes: { id: number; action: string; payload: any; status: string; attempts: number; error_code: string | null; idem_key: string; log: string[]; at: string }[]
}

const EVENT_LABEL: Record<string, string> = {
  conversation_started: 'Conversation opened', msg_in: 'Customer replied', nlu: 'Understood', tms_write_attempt: 'TMS write sent',
  tms_write_succeeded: 'TMS write confirmed', tms_write_verified_after_loss: 'Response lost: verified by read-back', tms_write_failed: 'TMS rejected write',
  tms_write_unknown: 'TMS write outcome unknown (reconciler)', tms_write_deduped: 'Duplicate write suppressed', tms_write_blocked: 'Second reschedule blocked',
  tms_write_reconciled: 'Reconciler finished write', reminder_sent: 'Reminder sent', handoff: 'Handed to desk', human_takeover: 'Desk took over',
  handback_to_bot: 'Handed back to bot', agent_msg: 'Desk agent message', opt_out: 'Customer opted out (STOP)', resolved: 'Resolved',
  closed_abuse: 'Closed politely (abuse)', promise_request_declined: 'Declined refund/discount request', pincode_checked: 'Pincode serviceability checked',
  pincode_rejected: 'Malformed pincode rejected', ops_resolution: 'Desk resolved via TMS', ops_correction: 'Outcome corrected (training signal)',
  voice_call_placed: 'Voice call placed', voice_answer: 'Voice call answered', voice_say: 'Voice response', voice_decline: 'Voice call declined',
  voice_call_deferred: 'Voice call held for quiet hours', agent_note: 'Desk note (internal)', tms_status_changed: 'TMS status changed',
  tms_drift: 'TMS disagrees with our outcome', delivered_after_rescue: 'Delivered after rescue', desk_ack: 'Desk checked and cleared flag',
  telegram_linked: 'Customer moved to Telegram', telegram_link_refused: 'Telegram link refused (another account)', customer_disputes_attempt: 'Customer says nobody came',
  address_kept: 'Customer confirmed address on file', stuck_repeating: 'Same question repeated',
}
const EVENT_TONE = (t: string) => t.includes('failed') || t === 'handoff' || t === 'tms_write_blocked' || t === 'tms_drift' ? 'bg-destructive ring-destructive/20' :
  t === 'agent_note' ? 'bg-primary ring-primary/20' : t === 'delivered_after_rescue' || t.includes('succeeded') || t === 'resolved' || t === 'ops_resolution' ? 'bg-success ring-success/20' :
  t.includes('verified') || t.includes('deduped') ? 'bg-warning ring-warning/25' : t.startsWith('telegram') ? 'bg-telegram ring-telegram/20' : 'bg-muted-foreground/40 ring-muted-foreground/10'

function eventDetail(e: Detail['timeline'][number]): string {
  const d = e.data || {}
  if (e.type === 'nlu') return `${d.intent} · ${d.tier} · ${Math.round((d.confidence || 0) * 100)}% · ${LANG_LABEL[d.lang] || d.lang}`
  if (e.type.startsWith('tms_write')) return [d.action, d.attempts && `${d.attempts} attempt(s)`, d.error, d.reason].filter(Boolean).join(' · ')
  if (e.type === 'pincode_checked') return `${d.pincode}: ${d.result?.serviceable ? 'serviceable' : 'not serviceable'}`
  if (e.type === 'handoff') return d.reason?.replace(/_/g, ' ') || ''
  if (e.type === 'ops_resolution') return `${d.action} by ${d.agent} → ${d.status}`
  if (e.type === 'conversation_started') return `${d.source} · ${LANG_LABEL[d.lang] || d.lang}`
  if (e.type === 'agent_note') return `${d.agent}: ${d.text}`
  if (e.type === 'tms_status_changed') return `${d.from || '?'} → ${d.to}`
  if (e.type === 'tms_drift') return DRIFT_LABEL[d.kind] || d.kind
  if (e.type === 'human_takeover' && d.from) return `${d.agent} (took over from ${d.from})`
  if (e.type === 'desk_ack') return [d.agent, d.note].filter(Boolean).join(': ')
  return d.agent || d.matched || d.ask || ''
}

const time = (iso: string, sec = false) => new Date(iso).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', ...(sec ? { second: '2-digit' } : {}) })

function Banner({ tone, icon: Icon, children }: { tone: 'warning' | 'danger'; icon: typeof AlertTriangle; children: ReactNode }) {
  return (
    <motion.div initial={{ opacity: 0, y: -4 }} animate={{ opacity: 1, y: 0 }}
      className={cn('flex flex-wrap items-center gap-3 rounded-xl border px-4 py-2.5 text-sm',
        tone === 'danger' ? 'border-destructive/30 bg-destructive/5' : 'border-warning/40 bg-warning/10')}>
      <Icon className={cn('size-4 shrink-0', tone === 'danger' ? 'text-destructive' : 'text-warning-foreground')} />{children}
    </motion.div>
  )
}

export default function Conversation() {
  const { id } = useParams()
  const qc = useQueryClient()
  const { data, error } = useQuery({ queryKey: ['conv', id], queryFn: () => api<Detail>(`/api/ops/conversations/${id}`), refetchInterval: 10000 })
  const [text, setText] = useState('')
  const [warning, setWarning] = useState('')
  const [busy, setBusy] = useState(false)
  const [conflict, setConflict] = useState('')
  const [compose, setCompose] = useState<'reply' | 'note'>('reply')
  const endRef = useRef<HTMLDivElement>(null)
  useEffect(() => { endRef.current?.scrollIntoView({ block: 'end', behavior: 'smooth' }) }, [data?.messages.length])
  const refresh = () => qc.invalidateQueries({ queryKey: ['conv', id] })

  if (error) return <ErrorState error={error} />
  if (!data) return <div className="space-y-4"><Skeleton className="h-16 w-full" /><div className="grid gap-4 lg:grid-cols-[1fr_380px]"><Skeleton className="h-[560px]" /><Skeleton className="h-[560px]" /></div></div>
  const c = data.conversation
  const sh = data.shipment
  const human = c.mode === 'human'
  const mine = human && (!c.taken_over_by || c.taken_over_by === agentName())
  const optedOut = c.status === 'opted_out'
  const tg = data.telegram

  const post = async (path: string, json: any) => { setBusy(true); try { return await api(`/api/ops/conversations/${id}/${path}`, { method: 'POST', json }) } finally { setBusy(false); refresh() } }
  const takeover = async (force = false) => {
    try { await post('takeover', { agent: agentName(), force }); setConflict(''); toast.success('You are handling this chat', { description: 'The bot is paused until you hand it back.' }) } catch (e) {
      if (e instanceof ApiError && e.status === 409) setConflict(e.body?.detail?.taken_over_by || 'another agent')
      else toast.error((e as Error).message)
    }
  }
  const addNote = async () => { await post('note', { agent: agentName(), text }); setText(''); toast.success('Note added to the timeline') }
  const sync = async () => {
    try { const r = await post('sync', {}); toast.info(r.changed ? `TMS status now ${r.status}` : `No change (${r.status})`) } catch (e) { toast.error((e as Error).message) }
  }
  const send = async (force = false) => {
    const r = await post('send', { agent: agentName(), text, force })
    if (r.warning) setWarning(r.warning)
    else if (r.error) setWarning(r.error)
    else { setText(''); setWarning('') }
  }

  return (
    <div className="space-y-4">
      <Card className="flex-row flex-wrap items-center gap-3 px-4 py-3">
        <Button variant="ghost" size="icon" asChild aria-label="Back to queue"><Link to="/"><ArrowLeft /></Link></Button>
        <Channel channel={c.channel} voice={c.voice_call?.status} className="size-9 rounded-lg" />
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2">
            <h1 className="font-mono text-lg font-semibold">{c.awb}</h1>
            <StatusBadge status={c.status} mode={c.mode} />
            <OutcomeChip outcome={c.outcome} />
          </div>
          <div className="mt-0.5 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-muted-foreground">
            <span>{c.brand}</span><Reason code={c.reason_code} /><span>{LANG_LABEL[c.lang]}</span>
            {c.taken_over_by && human && <span className="inline-flex items-center gap-1 text-human"><UserRound className="size-3" />{c.taken_over_by}</span>}
          </div>
        </div>
        <div className="ml-auto flex flex-wrap gap-2">
          {tg?.enabled && tg.url && (
            <Tooltip>
              <TooltipTrigger asChild>
                <Button variant="outline" className={cn(tg.linked && 'border-telegram/40 text-telegram')}
                  onClick={async () => { await navigator.clipboard.writeText(tg.url!); toast.success('Telegram link copied', { description: 'Send it to the customer to continue there.' }) }}>
                  <Send data-icon="inline-start" />{tg.linked ? 'On Telegram' : 'Telegram link'}{!tg.linked && <Copy data-icon="inline-end" />}
                </Button>
              </TooltipTrigger>
              <TooltipContent>{tg.linked ? `Linked ${tg.linked_at ? new Date(tg.linked_at).toLocaleString() : ''}. Replies reach the customer in Telegram.` : 'Copy the deep link that opens this chat in Telegram'}</TooltipContent>
            </Tooltip>)}
          <Button variant="outline" asChild><a href={`/chat/${c.chat_token}`} target="_blank" rel="noreferrer">Customer view <ExternalLink data-icon="inline-end" /></a></Button>
          {!human ? <Button disabled={busy || optedOut} onClick={() => takeover()}><UserRound data-icon="inline-start" />Take over</Button>
            : c.taken_over_by && c.taken_over_by !== agentName()
              ? <Button disabled={busy} onClick={() => takeover(true)}><UserRound data-icon="inline-start" />Take over from {c.taken_over_by}</Button>
              : <Button variant="secondary" disabled={busy} onClick={() => post('handback', { agent: agentName() })}><Bot data-icon="inline-start" />Hand back to bot</Button>}
        </div>
      </Card>

      <AnimatePresence>
        {conflict && (
          <Banner tone="warning" icon={AlertTriangle}>
            <span className="flex-1"><b>{conflict}</b> is already handling this chat. Two people replying at once confuses the customer.</span>
            <Button size="sm" variant="outline" onClick={() => takeover(true)}>Take over anyway</Button>
            <Button size="sm" variant="ghost" onClick={() => setConflict('')}>Leave it</Button>
          </Banner>)}
      </AnimatePresence>
      {c.drift && (
        <Banner tone="danger" icon={FileWarning}>
          <span className="flex-1"><b>TMS mismatch:</b> {DRIFT_LABEL[c.drift] || c.drift} (TMS status <span className="font-mono text-xs">{c.tms_status}</span>). Check with the courier, then fix it below or clear the flag.</span>
          <Button size="sm" variant="outline" disabled={busy} onClick={sync}><RefreshCw data-icon="inline-start" />Re-check TMS</Button>
          <Button size="sm" variant="outline" disabled={busy} onClick={() => post('ack', { agent: agentName() })}><Check data-icon="inline-start" />Checked, clear flag</Button>
        </Banner>)}

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-[minmax(0,1fr)_380px]">
        <div className="space-y-4">
          <Card className="h-[600px] gap-0 overflow-hidden py-0">
            <div className="flex-1 space-y-2 overflow-y-auto bg-wa-bg p-4 scrollbar-thin dark:bg-[oklch(0.19_0.01_200)]"
              style={{ backgroundImage: 'radial-gradient(color-mix(in oklch, var(--foreground) 6%, transparent) 1px, transparent 1px)', backgroundSize: '18px 18px' }}>
              <AnimatePresence initial={false}>
                {data.messages.map(m => {
                  const out = m.direction === 'out'
                  const who = m.sender === 'agent' ? `Desk · ${m.meta?.agent || ''}` : m.sender === 'bot' ? (m.meta?.template === 'reminder' ? 'Bot · reminder' : 'Bot')
                    : m.meta?.channel === 'voice' ? 'Customer · voice' : m.meta?.channel === 'telegram' ? 'Customer · Telegram' : 'Customer'
                  return (
                    <motion.div key={m.id} layout initial={{ opacity: 0, y: 6, scale: 0.98 }} animate={{ opacity: 1, y: 0, scale: 1 }} transition={{ duration: 0.2 }}
                      className={cn('flex', out ? 'justify-end' : 'justify-start')}>
                      <div className={cn('max-w-[78%] rounded-2xl px-3 py-2 text-sm shadow-sm',
                        out ? (m.sender === 'agent' ? 'rounded-br-md bg-[oklch(0.93_0.05_295)] text-[oklch(0.25_0.05_295)]' : 'rounded-br-md bg-wa-out text-[oklch(0.22_0.03_150)]')
                          : 'rounded-bl-md bg-white text-[oklch(0.2_0.01_260)]')}>
                        <div className="mb-0.5 flex items-center gap-1 text-[10px] font-semibold uppercase tracking-wide opacity-60">
                          {m.sender === 'bot' ? <Sparkles className="size-3" /> : m.sender === 'agent' ? <UserRound className="size-3" /> : m.meta?.channel === 'telegram' ? <Send className="size-3" /> : m.meta?.channel === 'voice' ? <PhoneCall className="size-3" /> : null}
                          {who}
                        </div>
                        <div className="whitespace-pre-wrap leading-relaxed">{m.text}</div>
                        <div className="mt-0.5 flex items-center justify-end gap-1 text-[10px] opacity-55">{time(m.at)}{out && <CheckCheck className="size-3" />}</div>
                      </div>
                    </motion.div>)
                })}
              </AnimatePresence>
              <div ref={endRef} />
            </div>
            <div className="border-t bg-card p-3">
              <div className="mb-2 flex items-center gap-2">
                <Tabs value={compose} onValueChange={v => setCompose(v as 'reply' | 'note')}>
                  <TabsList className="h-8">
                    <TabsTrigger value="reply" className="text-xs">Reply to customer</TabsTrigger>
                    <TabsTrigger value="note" className="text-xs"><NotebookPen />Internal note</TabsTrigger>
                  </TabsList>
                </Tabs>
                {compose === 'reply' && mine && !optedOut && <Macros id={id!} onPick={t => setText(t)} />}
              </div>
              {compose === 'note' ? (
                <div className="flex gap-2">
                  <Input className="flex-1 border-warning/40 bg-warning/5" placeholder="Note for the desk (never sent to the customer)" value={text} maxLength={1000}
                    onChange={e => setText(e.target.value)} onKeyDown={e => e.key === 'Enter' && text.trim() && addNote()} />
                  <Button variant="outline" disabled={!text.trim() || busy} onClick={addNote}>Add note</Button>
                </div>
              ) : optedOut ? <div className="flex items-center gap-2 text-sm text-muted-foreground"><ShieldCheck className="size-4" />The customer said STOP. Messaging is blocked by policy.</div>
                : human && !mine ? (
                  <div className="flex items-center justify-between gap-2 text-sm text-muted-foreground">
                    <span>{c.taken_over_by} is handling this chat. Add an internal note, or take over to reply.</span>
                    <Button variant="outline" onClick={() => takeover(true)}>Take over</Button>
                  </div>
                ) : !human ? (
                  <div className="flex items-center justify-between gap-2 text-sm text-muted-foreground">
                    <span className="flex items-center gap-2"><Bot className="size-4" />The bot is handling this conversation. Take over to reply as the desk.</span>
                    <Button onClick={() => takeover()}>Take over</Button>
                  </div>
                ) : (
                  <div className="space-y-2">
                    {warning && <div className="flex items-center justify-between gap-2 rounded-lg border border-warning/40 bg-warning/10 px-3 py-2 text-sm"><span className="flex items-center gap-2"><AlertTriangle className="size-4 text-warning-foreground" />{warning}</span>
                      <Button size="sm" variant="ghost" onClick={() => send(true)}>Send anyway</Button></div>}
                    <div className="flex gap-2">
                      <Input className="flex-1" placeholder={`Reply as the desk (customer language: ${LANG_LABEL[c.lang]})${tg?.linked ? ' · goes to Telegram' : ''}`} value={text}
                        onChange={e => setText(e.target.value)} onKeyDown={e => e.key === 'Enter' && text.trim() && send()} />
                      <Button disabled={!text.trim() || busy} onClick={() => send()}>{busy ? <Loader2 className="animate-spin" /> : <Send />}Send</Button>
                    </div>
                  </div>
                )}
            </div>
          </Card>
          <ResolvePanel id={id!} sh={sh} disabled={busy || optedOut} onDone={refresh} />
        </div>

        <div className="space-y-4">
          <Section title="Shipment" right={<Pill tone="neutral" className="font-mono text-[11px]">{sh.tms_status}</Pill>}>
            <dl className="grid grid-cols-[104px_1fr] gap-x-3 gap-y-2 text-sm">
              <dt className="text-muted-foreground">Customer</dt><dd>{sh.customer_name} <span className="font-mono text-xs text-muted-foreground">{sh.phone}</span></dd>
              <dt className="text-muted-foreground">Courier remark</dt><dd>{sh.courier_remark || '-'}</dd>
              <dt className="text-muted-foreground">Attempt</dt><dd>#{sh.attempt_no} · {sh.attempted_at ? new Date(sh.attempted_at).toLocaleString() : '-'}</dd>
              <dt className="flex items-center gap-1 text-muted-foreground"><Wallet className="size-3.5" />COD</dt><dd className="tabular">₹{sh.cod_amount}</dd>
              <dt className="flex items-center gap-1 text-muted-foreground"><MapPin className="size-3.5" />Address</dt><dd>{sh.address?.line1}{sh.address?.landmark ? `, near ${sh.address.landmark}` : ''}, {sh.address?.city} {sh.address?.pincode}</dd>
              <dt className="flex items-center gap-1 text-muted-foreground"><Package className="size-3.5" />Items</dt><dd>{(sh.items || []).map((i: any) => i.name).join(', ')}</dd>
              {data.ctx.tms_synced_at && <><dt className="text-muted-foreground">TMS checked</dt><dd className="text-xs text-muted-foreground">{time(data.ctx.tms_synced_at)}{sh.opted_out && ' · opted out'}</dd></>}
            </dl>
          </Section>
          <Section title="Structured outcome">
            <dl className="grid grid-cols-[104px_1fr] gap-x-3 gap-y-2 text-sm">
              <dt className="text-muted-foreground">State</dt><dd className="font-mono text-xs">{data.ctx.state}{data.ctx.pending_kind && ` · pending ${data.ctx.pending_kind}`}</dd>
              {Object.entries(data.ctx.slots || {}).filter(([k]) => !k.startsWith('_')).map(([k, v]) => <Fragment key={k}><dt className="text-muted-foreground">{k}</dt><dd className="font-mono text-xs">{String(v)}</dd></Fragment>)}
              {data.ctx.outcome_detail?.payment_link && <><dt className="text-muted-foreground">Payment link</dt><dd className="truncate text-xs">{data.ctx.outcome_detail.payment_link}</dd></>}
              {c.voice_call?.status && <><dt className="text-muted-foreground">Voice call</dt><dd className="flex items-center gap-1 text-xs"><PhoneCall className="size-3" />{c.voice_call.status}</dd></>}
              {tg?.linked && <><dt className="text-muted-foreground">Channel</dt><dd className="flex items-center gap-1 text-xs text-telegram"><Send className="size-3" />Telegram</dd></>}
            </dl>
          </Section>
          <Card className="gap-0 py-0">
            <Tabs defaultValue="timeline" className="gap-0">
              <div className="border-b p-2">
                <TabsList className="w-full">
                  <TabsTrigger value="timeline" className="text-xs">Timeline <span className="text-muted-foreground">{data.timeline.length}</span></TabsTrigger>
                  <TabsTrigger value="writes" className="text-xs">TMS writes <span className="text-muted-foreground">{data.writes.length}</span></TabsTrigger>
                  <TabsTrigger value="tms" className="text-xs">Live TMS</TabsTrigger>
                </TabsList>
              </div>
              <div className="max-h-[540px] overflow-y-auto p-4 scrollbar-thin">
                <TabsContent value="timeline">
                  <ol className="relative space-y-3 before:absolute before:bottom-1 before:left-[4px] before:top-1 before:w-px before:bg-border">
                    {data.timeline.map(e => (
                      <li key={e.id} className="relative flex gap-3 pl-0 text-xs">
                        <span className={cn('relative mt-1 size-[9px] shrink-0 rounded-full ring-4', EVENT_TONE(e.type))} aria-hidden />
                        <div className="min-w-0 flex-1"><div className="font-medium">{EVENT_LABEL[e.type] || e.type.replace(/_/g, ' ')}</div><div className="truncate text-muted-foreground">{eventDetail(e)}</div></div>
                        <span className="shrink-0 text-muted-foreground tabular">{time(e.at, true)}</span>
                      </li>))}
                  </ol>
                </TabsContent>
                <TabsContent value="writes" className="space-y-3">
                  {data.writes.length === 0 ? <div className="text-sm text-muted-foreground">No TMS writes for this shipment.</div> : data.writes.map(w => (
                    <div key={w.id} className="rounded-xl border bg-muted/20 p-3 text-xs">
                      <div className="flex items-center justify-between"><b className="font-mono">{w.action}</b>
                        <Pill tone={w.status.startsWith('succ') || w.status.startsWith('verif') ? 'success' : w.status === 'pending' ? 'neutral' : 'danger'}>{w.status.replace(/_/g, ' ')}</Pill></div>
                      <pre className="mt-2 whitespace-pre-wrap font-mono text-[11px] text-muted-foreground">{JSON.stringify(w.payload)}</pre>
                      <div className="mt-1 truncate font-mono text-[10px] text-muted-foreground">Idempotency-Key: {w.idem_key}</div>
                      <ul className="mt-1 list-disc pl-4 text-[11px] text-muted-foreground">{w.log.map((l, i) => <li key={i}>{l}</li>)}</ul>
                    </div>))}
                </TabsContent>
                <TabsContent value="tms"><TmsRecord id={id!} /></TabsContent>
              </div>
            </Tabs>
          </Card>
        </div>
      </div>
    </div>
  )
}

function Macros({ id, onPick }: { id: string; onPick: (t: string) => void }) {
  const { data } = useQuery({ queryKey: ['macros', id, agentName()], queryFn: () => api<{ lang: string; macros: { id: string; title: string; text: string }[] }>(`/api/ops/conversations/${id}/macros?agent=${encodeURIComponent(agentName())}`) })
  if (!data) return null
  return (
    <Select value="" onValueChange={v => { const m = data.macros.find(x => x.id === v); if (m) onPick(m.text) }}>
      <SelectTrigger size="sm" className="ml-auto h-8 w-56 text-xs" aria-label="Insert a canned reply"><SelectValue placeholder={`Canned reply (${LANG_LABEL[data.lang] || data.lang})…`} /></SelectTrigger>
      <SelectContent>{data.macros.map(m => <SelectItem key={m.id} value={m.id}>{m.title}</SelectItem>)}</SelectContent>
    </Select>
  )
}

function TmsRecord({ id }: { id: string }) {
  const { data, error, isLoading } = useQuery({ queryKey: ['tms', id], queryFn: () => api(`/api/ops/conversations/${id}/tms`) })
  if (isLoading) return <div className="flex items-center gap-2 text-sm text-muted-foreground"><Loader2 className="size-4 animate-spin" />Reading from TMS…</div>
  if (error) return <div className="text-sm text-destructive">{(error as Error).message}</div>
  return (
    <div className="space-y-2 text-xs">
      <div className="flex flex-wrap items-center gap-2"><Pill tone="primary">{data.status}</Pill>{data.next_attempt && <span>next {data.next_attempt.date} {data.next_attempt.slot}</span>}{data.opted_out && <Pill>opted out</Pill>}</div>
      <ol className="space-y-1.5">{(data.timeline || []).map((e: any, i: number) => <li key={i} className="rounded-lg border bg-muted/30 px-2.5 py-1.5"><b>{e.event}</b> <span className="text-muted-foreground">{e.detail}</span><div className="text-[10px] text-muted-foreground">{e.at}</div></li>)}</ol>
    </div>
  )
}

function Field({ label, children, className }: { label: string; children: ReactNode; className?: string }) {
  return <div className={cn('space-y-1.5', className)}><Label className="text-xs text-muted-foreground">{label}</Label>{children}</div>
}

function ResolvePanel({ id, sh, disabled, onDone }: { id: string; sh: any; disabled: boolean; onDone: () => void }) {
  const [action, setAction] = useState('reattempt')
  const tomorrow = new Date(Date.now() + 86400000 + 5.5 * 3600000).toISOString().slice(0, 10)
  const [date, setDate] = useState(tomorrow)
  const [slot, setSlot] = useState('morning')
  const [line1, setLine1] = useState(sh.address?.line1 || '')
  const [landmark, setLandmark] = useState(sh.address?.landmark || '')
  const [pincode, setPincode] = useState(sh.address?.pincode || '')
  const [note, setNote] = useState('')
  const [pin, setPin] = useState<string>('')
  const [correct, setCorrect] = useState('reattempt_scheduled')
  const [writing, setWriting] = useState(false)
  const [existing, setExisting] = useState<{ date: string; slot: string } | null>(null)

  const payload = () => action === 'reattempt' ? { date, slot, note: note || 'Scheduled by NDR desk' } : action === 'address' ? { line1, landmark, city: sh.address?.city || '', pincode }
    : action === 'payment-mode' ? { mode: 'prepaid' } : action === 'rto' ? { reason: note || 'Confirmed with customer by NDR desk' } : {}
  const write = async (override: boolean) => {
    setWriting(true); setExisting(null)
    try {
      const r = await api(`/api/ops/conversations/${id}/action`, { method: 'POST', json: { agent: agentName(), action, payload: payload(), note, override } })
      if (r.error === 'SECOND_RESCHEDULE_BLOCKED') { setExisting(r.body?.existing || null); toast.warning('Re-attempt already booked', { description: 'Nothing was written. Replace it only after talking to the customer.' }) }
      else if (r.error) toast.error(`TMS: ${r.status}`, { description: r.error })
      else toast.success('Written to the TMS', { description: `${action} · ${r.status.replace(/_/g, ' ')}` })
    } catch (e) { toast.error((e as Error).message) }
    setWriting(false); onDone()
  }
  return (
    <Section title="Resolve in TMS" description="Desk actions use the same idempotent outbox as the bot: double-clicks never double-book.">
      <div className="flex flex-wrap items-end gap-3">
        <Field label="Action">
          <Select value={action} onValueChange={setAction}><SelectTrigger className="w-48"><SelectValue /></SelectTrigger>
            <SelectContent>
              <SelectItem value="reattempt">Schedule re-attempt</SelectItem><SelectItem value="address">Update address</SelectItem>
              <SelectItem value="payment-mode">Switch to prepaid</SelectItem><SelectItem value="rto">Confirm RTO</SelectItem><SelectItem value="opt-out">Opt out</SelectItem>
            </SelectContent></Select>
        </Field>
        {action === 'reattempt' && <>
          <Field label="Date (today to +3, no Sunday)"><Input type="date" className="w-40" value={date} onChange={e => setDate(e.target.value)} /></Field>
          <Field label="Slot"><Select value={slot} onValueChange={setSlot}><SelectTrigger className="w-32"><SelectValue /></SelectTrigger>
            <SelectContent>{['morning', 'afternoon', 'evening'].map(s => <SelectItem key={s} value={s}>{s}</SelectItem>)}</SelectContent></Select></Field>
        </>}
        {action === 'address' && <>
          <Field label="Line 1" className="min-w-48 flex-1"><Input value={line1} onChange={e => setLine1(e.target.value)} /></Field>
          <Field label="Landmark"><Input value={landmark} onChange={e => setLandmark(e.target.value)} /></Field>
          <Field label="Pincode"><Input className="w-28" value={pincode} onChange={e => setPincode(e.target.value)}
            onBlur={async () => { try { const p = await api(`/api/ops/pincode/${pincode}`); setPin(p.serviceable ? 'serviceable' : p.valid ? 'not serviceable' : 'invalid') } catch { setPin('') } }} /></Field>
          {pin && <Pill tone={pin === 'serviceable' ? 'success' : 'danger'} className="mb-1.5">{pin}</Pill>}
        </>}
        {(action === 'reattempt' || action === 'rto') && <Field label="Note" className="min-w-48 flex-1"><Input value={note} onChange={e => setNote(e.target.value)} /></Field>}
        <Button disabled={disabled || writing} onClick={() => write(false)}>{writing && <Loader2 className="animate-spin" data-icon="inline-start" />}Write to TMS</Button>
      </div>
      <AnimatePresence>
        {existing && (
          <motion.div initial={{ opacity: 0, height: 0 }} animate={{ opacity: 1, height: 'auto' }} exit={{ opacity: 0, height: 0 }}
            className="mt-3 flex flex-wrap items-center gap-3 rounded-xl border border-warning/40 bg-warning/10 px-3 py-2 text-sm">
            <AlertTriangle className="size-4 text-warning-foreground" />
            <span className="flex-1">A re-attempt is already booked for <b>{existing.date} {existing.slot}</b>. Replacing it overwrites that booking in the TMS.</span>
            <Button size="sm" variant="outline" onClick={() => write(true)}>Replace booking</Button>
            <Button size="sm" variant="ghost" onClick={() => setExisting(null)}>Keep existing</Button>
          </motion.div>)}
      </AnimatePresence>
      <div className="mt-4 flex flex-wrap items-end gap-3 border-t pt-4">
        <Field label="Bot got it wrong? Correct outcome">
          <Select value={correct} onValueChange={setCorrect}><SelectTrigger className="w-52"><SelectValue /></SelectTrigger>
            <SelectContent>{['reattempt_scheduled', 'address_updated', 'prepaid', 'rto_confirmed', 'opted_out', 'closed_abuse', 'handoff'].map(o => <SelectItem key={o} value={o}>{o.replace(/_/g, ' ')}</SelectItem>)}</SelectContent></Select>
        </Field>
        <Button variant="outline" onClick={async () => { await api(`/api/ops/conversations/${id}/correction`, { method: 'POST', json: { agent: agentName(), correct_outcome: correct, note } }); toast.success('Correction logged', { description: 'Feeds the next Laya / DPO training run.' }); onDone() }}>Log correction</Button>
        <span className="pb-2 text-xs text-muted-foreground">Becomes a labelled sample and a preference pair for the offline learning loop.</span>
      </div>
    </Section>
  )
}

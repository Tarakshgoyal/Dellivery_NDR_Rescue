import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { AnimatePresence, motion } from 'motion/react'
import { QRCodeSVG } from 'qrcode.react'
import { toast } from 'sonner'
import {
  AlertTriangle, ArrowRight, Check, CheckCircle2, Copy, Download, ExternalLink, Hand, Loader2, MessageSquareText, Plus, RefreshCw, Search, Send, UserRound, X,
} from 'lucide-react'
import { api, ago, ConvSummary, download, DRIFT_LABEL, LANG_LABEL, REASON_LABEL } from '@/api'
import type { Session } from '@/App'
import { Channel, EmptyState, ErrorState, Lang, OutcomeChip, PageHeader, Reason, StatCard, StatusBadge } from '@/components/domain'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Skeleton } from '@/components/ui/skeleton'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { cn } from '@/lib/utils'

type Filters = { status: string; reason: string; brand: string; lang: string; needs_human: string; source: string; q: string }
const EMPTY: Filters = { status: '', reason: '', brand: '', lang: '', needs_human: '', source: '', q: '' }
const ALL = '__all'

const STATUS_OPTS: [string, string][] = [['opened', 'Awaiting reply'], ['collecting,confirming', 'In conversation'], ['handoff', 'Needs human'],
  ['resolved', 'Resolved'], ['opted_out', 'Opted out'], ['closed_abuse', 'Closed (abuse)']]

function FilterSelect({ value, onChange, placeholder, options, className }:
  { value: string; onChange: (v: string) => void; placeholder: string; options: [string, string][]; className?: string }) {
  return (
    <Select value={value || ALL} onValueChange={v => onChange(v === ALL ? '' : v)}>
      <SelectTrigger size="sm" className={cn('h-8 min-w-36 bg-background', value && 'border-primary/40 text-primary', className)}><SelectValue placeholder={placeholder} /></SelectTrigger>
      <SelectContent>
        <SelectItem value={ALL}>{placeholder}</SelectItem>
        {options.map(([v, l]) => <SelectItem key={v} value={v}>{l}</SelectItem>)}
      </SelectContent>
    </Select>
  )
}

function SlaAge({ c }: { c: ConvSummary }) {
  const m = c.age_min ?? 0
  const open = !c.resolved_at && c.status !== 'opted_out'
  const tone = !open ? 'text-muted-foreground' : m > 120 ? 'font-medium text-destructive' : m > 30 ? 'text-warning-foreground' : 'text-muted-foreground'
  return <span className={cn('inline-flex items-center gap-1 whitespace-nowrap text-xs tabular', tone)}>{open && m > 120 && <AlertTriangle className="size-3" />}{ago(c.created_at)}</span>
}

const initials = (n: string) => (n || '?').slice(0, 1).toUpperCase()

export default function Queue({ session }: { session?: Session }) {
  const nav = useNavigate()
  const [f, setF] = useState<Filters>(EMPTY)
  const [showSim, setShowSim] = useState(false)
  const params = new URLSearchParams(Object.entries(f).filter(([, v]) => v) as [string, string][])
  const { data, isLoading, error } = useQuery({
    queryKey: ['convs', f], queryFn: () => api<{ total: number; items: ConvSummary[]; facets: Record<string, Record<string, number>> }>(`/api/ops/conversations?limit=200&${params}`),
    refetchInterval: 15000,
  })
  const all = useQuery({ queryKey: ['convs', 'facets'], queryFn: () => api<{ total: number; facets: Record<string, Record<string, number>> }>('/api/ops/conversations?limit=1'), refetchInterval: 15000 })
  const set = (k: keyof Filters) => (v: string) => setF({ ...f, [k]: v })
  const facets = all.data?.facets || data?.facets || {}
  const st = facets.status || {}
  const brands = Object.keys(facets.brand || {}).filter(Boolean).sort()
  const human = facets.needs_human?.true || 0
  const active = (st.opened || 0) + (st.collecting || 0) + (st.confirming || 0)
  const total = all.data?.total ?? 0
  const resolvedPct = total ? Math.round(((st.resolved || 0) / total) * 100) : 0

  const exportCsv = async () => {
    try { await download(`/api/ops/export.csv?${params}`, `ndr-outcomes-${new Date().toISOString().slice(0, 10)}.csv`); toast.success('CSV downloaded', { description: 'Masked phone numbers, no names or addresses.' }) }
    catch (e) { toast.error('Export failed', { description: (e as Error).message }) }
  }

  return (
    <div className="space-y-5">
      <PageHeader title="Live queue" description="Every NDR conversation, newest activity first. Chats that need a person are pinned to the top."
        actions={<>
          <Button variant="outline" onClick={exportCsv}><Download data-icon="inline-start" />Export CSV</Button>
          <IngestButton />
          <Button onClick={() => setShowSim(true)}><Plus data-icon="inline-start" />Simulate NDR</Button>
        </>} />

      <div className="grid grid-cols-2 gap-3 xl:grid-cols-4">
        <StatCard label="Conversations" value={total} icon={MessageSquareText} sub={`${Object.keys(facets.brand || {}).length} brands · ${Object.keys(facets.lang || {}).length} languages`} />
        <StatCard label="In progress" value={active} icon={Loader2} sub={`${st.confirming || 0} waiting for a yes`} />
        <StatCard label="Needs a person" value={human} icon={Hand} tone={human ? 'bad' : 'good'} sub={human ? 'No reply, asked for a human, or TMS mismatch' : 'Nothing waiting'} />
        <StatCard label="Resolved" value={st.resolved || 0} icon={CheckCircle2} tone="good" sub={`${resolvedPct}% of all conversations`} target={{ pct: resolvedPct, label: 'Share of conversations resolved' }} />
      </div>

      <AnimatePresence>
        {human > 0 && f.needs_human !== 'true' && (
          <motion.button initial={{ opacity: 0, y: -6 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0, y: -6 }}
            onClick={() => setF({ ...EMPTY, needs_human: 'true' })}
            className="flex w-full items-center gap-3 rounded-xl border border-destructive/25 bg-destructive/5 px-4 py-2.5 text-left text-sm transition-colors hover:bg-destructive/10">
            <span className="grid size-7 place-items-center rounded-lg bg-destructive/10 text-destructive"><Hand className="size-4" /></span>
            <span className="flex-1"><b>{human}</b> conversation{human > 1 ? 's are' : ' is'} waiting for the desk.</span>
            <span className="flex items-center gap-1 font-medium text-destructive">Show them <ArrowRight className="size-4" /></span>
          </motion.button>)}
      </AnimatePresence>

      <Card className="gap-0 overflow-hidden py-0">
        <div className="flex flex-wrap items-center gap-2 border-b p-3">
          <div className="relative">
            <Search className="pointer-events-none absolute left-2.5 top-1/2 size-4 -translate-y-1/2 text-muted-foreground" />
            <Input className="h-8 w-56 pl-8" placeholder="Search AWB…" value={f.q} onChange={e => setF({ ...f, q: e.target.value })} />
          </div>
          <FilterSelect value={f.status} onChange={set('status')} placeholder="All statuses" options={STATUS_OPTS} />
          <FilterSelect value={f.reason} onChange={set('reason')} placeholder="All reasons" options={Object.entries(REASON_LABEL)} />
          <FilterSelect value={f.lang} onChange={set('lang')} placeholder="All languages" options={Object.entries(LANG_LABEL)} />
          <FilterSelect value={f.brand} onChange={set('brand')} placeholder="All brands" options={brands.map(b => [b, b])} />
          <FilterSelect value={f.source} onChange={set('source')} placeholder="All sources" options={['poller', 'webhook', 'demo', 'eval', 'live'].map(s => [s, s])} />
          {Object.values(f).some(Boolean) && <Button variant="ghost" size="sm" onClick={() => setF(EMPTY)}><X data-icon="inline-start" />Clear</Button>}
          <span className="ml-auto text-xs text-muted-foreground tabular">{data ? `${data.total} shown` : ''}</span>
        </div>

        {error ? <div className="p-4"><ErrorState error={error} /></div> : (
          <Table>
            <TableHeader className="bg-muted/40">
              <TableRow className="hover:bg-transparent">
                {['Shipment', 'Customer', 'Reason', 'Status', 'Outcome', 'Last message', 'Age'].map(h =>
                  <TableHead key={h} className="h-9 text-xs font-medium text-muted-foreground first:pl-4">{h}</TableHead>)}
              </TableRow>
            </TableHeader>
            <TableBody>
              {isLoading && Array.from({ length: 6 }).map((_, i) => (
                <TableRow key={i}>{Array.from({ length: 7 }).map((__, j) => <TableCell key={j} className="first:pl-4"><Skeleton className="h-4 w-full max-w-32" /></TableCell>)}</TableRow>))}
              {data?.items.length === 0 && (
                <TableRow className="hover:bg-transparent"><TableCell colSpan={7}>
                  <EmptyState title={Object.values(f).some(Boolean) ? 'No conversations match these filters' : 'No conversations yet'}>
                    Click <b>Simulate NDR</b> to create a failed delivery and chat as the customer, or <b>Pull from TMS</b>.
                  </EmptyState>
                </TableCell></TableRow>)}
              {data?.items.map(c => (
                <TableRow key={c.id} onClick={() => nav(`/c/${c.id}`)}
                  className={cn('cursor-pointer', c.needs_human && 'bg-destructive/[0.035] hover:bg-destructive/[0.06]')}>
                  <TableCell className="pl-4">
                    <div className="flex items-center gap-2.5">
                      <Channel channel={c.channel} voice={c.voice_call?.status} />
                      <div><div className="font-mono text-xs font-medium text-primary">{c.awb}</div><div className="text-xs text-muted-foreground">{c.brand}</div></div>
                    </div>
                  </TableCell>
                  <TableCell>
                    <div className="flex items-center gap-2">
                      <span className="grid size-7 shrink-0 place-items-center rounded-full bg-gradient-to-br from-primary/15 to-human/15 text-xs font-semibold text-primary">{initials(c.customer)}</span>
                      <div className="min-w-0"><div className="flex items-center gap-1.5 text-sm">{c.customer || '-'} <Lang code={c.lang} /></div>
                        <div className="font-mono text-[11px] text-muted-foreground">{c.phone}{c.city ? ` · ${c.city}` : ''}</div></div>
                    </div>
                  </TableCell>
                  <TableCell><Reason code={c.reason_code} /></TableCell>
                  <TableCell>
                    <div className="flex flex-col items-start gap-1">
                      <StatusBadge status={c.status} mode={c.mode} />
                      {c.handoff_reason && <span className="text-[11px] text-muted-foreground">{c.handoff_reason.replace(/_/g, ' ')}</span>}
                      {c.drift && <span className="inline-flex items-center gap-1 text-[11px] font-medium text-destructive" title={DRIFT_LABEL[c.drift]}><AlertTriangle className="size-3" />TMS mismatch</span>}
                      {c.mode === 'human' && c.taken_over_by && <span className="inline-flex items-center gap-1 text-[11px] text-muted-foreground"><UserRound className="size-3" />{c.taken_over_by}</span>}
                    </div>
                  </TableCell>
                  <TableCell><OutcomeChip outcome={c.outcome} /></TableCell>
                  <TableCell className="max-w-[300px] whitespace-normal">
                    {c.last_message ? <div className="text-xs"><span className="font-medium text-muted-foreground">{c.last_message.sender}: </span><span className="line-clamp-2">{c.last_message.text}</span></div> : '-'}
                  </TableCell>
                  <TableCell><SlaAge c={c} /></TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>)}
      </Card>
      <SimulateDialog open={showSim} onOpenChange={setShowSim} telegram={session?.telegram} />
    </div>
  )
}

function IngestButton() {
  const [busy, setBusy] = useState(false)
  return (
    <Button variant="outline" disabled={busy} onClick={async () => {
      setBusy(true)
      try {
        const r = await api('/api/ops/ingest/run?max_new=10', { method: 'POST' })
        if (r.skipped === 'quiet_hours') toast.info('Quiet hours', { description: `Outreach resumes ${new Date(r.resumes_at).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })} IST` })
        else toast.success(`${r.new_conversations ?? 0} new conversations`, { description: `${r.seen ?? 0} NDRs seen in the TMS` })
      } catch (e) { toast.error('Could not pull NDRs', { description: (e as Error).message }) }
      setBusy(false)
    }}><RefreshCw data-icon="inline-start" className={cn(busy && 'animate-spin')} />{busy ? 'Pulling…' : 'Pull from TMS'}</Button>
  )
}

function CopyField({ value }: { value: string }) {
  const [ok, setOk] = useState(false)
  return (
    <div className="flex gap-2">
      <Input readOnly value={value} className="h-8 flex-1 font-mono text-xs" onFocus={e => e.target.select()} />
      <Button variant="outline" size="icon" aria-label="Copy link" onClick={async () => { await navigator.clipboard.writeText(value); setOk(true); setTimeout(() => setOk(false), 1500) }}>
        {ok ? <Check className="text-success" /> : <Copy />}
      </Button>
    </div>
  )
}

function SimulateDialog({ open, onOpenChange, telegram }: { open: boolean; onOpenChange: (v: boolean) => void; telegram?: Session['telegram'] }) {
  const nav = useNavigate()
  const [reason, setReason] = useState('CUSTOMER_NOT_REACHABLE')
  const [lang, setLang] = useState('hi')
  const [name, setName] = useState('Priya Sharma')
  const [busy, setBusy] = useState(false)
  const [res, setRes] = useState<{ conversation_id: string; chat_token: string; awb: string; telegram_url?: string | null } | null>(null)
  const [err, setErr] = useState('')
  const chatUrl = res ? `${window.location.origin}/chat/${res.chat_token}` : ''
  const close = (v: boolean) => { onOpenChange(v); if (!v) setTimeout(() => { setRes(null); setErr('') }, 200) }
  return (
    <Dialog open={open} onOpenChange={close}>
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle>{res ? 'Customer chat is live' : 'Simulate a failed delivery'}</DialogTitle>
          <DialogDescription>{res ? <>NDR created for <span className="font-mono">{res.awb}</span>. Open it as the customer on the web or in Telegram.</> : 'Creates a fresh NDR in the TMS sandbox and opens a customer chat for it.'}</DialogDescription>
        </DialogHeader>
        {!res ? (
          <div className="space-y-3">
            <div className="space-y-1.5"><Label>Failure reason</Label>
              <Select value={reason} onValueChange={setReason}><SelectTrigger className="w-full"><SelectValue /></SelectTrigger>
                <SelectContent>{Object.entries(REASON_LABEL).map(([v, l]) => <SelectItem key={v} value={v}>{l}</SelectItem>)}</SelectContent></Select></div>
            <div className="space-y-1.5"><Label>Customer's preferred language</Label>
              <Select value={lang} onValueChange={setLang}><SelectTrigger className="w-full"><SelectValue /></SelectTrigger>
                <SelectContent><SelectItem value="en">English</SelectItem><SelectItem value="hi">Hindi</SelectItem><SelectItem value="ta">Tamil</SelectItem></SelectContent></Select></div>
            <div className="space-y-1.5"><Label htmlFor="sim-name">Customer name</Label><Input id="sim-name" value={name} onChange={e => setName(e.target.value)} /></div>
            {err && <div className="rounded-lg border border-destructive/30 bg-destructive/5 px-3 py-2 text-sm text-destructive">{err}</div>}
            <DialogFooter>
              <Button variant="outline" onClick={() => close(false)}>Cancel</Button>
              <Button disabled={busy} onClick={async () => {
                setBusy(true); setErr('')
                try { setRes(await api('/api/ops/simulate', { method: 'POST', json: { reason_code: reason, language: lang, customer_name: name } })) } catch (e) { setErr((e as Error).message) }
                setBusy(false)
              }}>{busy ? <><Loader2 className="animate-spin" data-icon="inline-start" />Creating…</> : 'Create NDR and start chat'}</Button>
            </DialogFooter>
          </div>
        ) : (
          <Tabs defaultValue={res.telegram_url ? 'telegram' : 'web'}>
            <TabsList className="w-full">
              <TabsTrigger value="web"><MessageSquareText />Web chat</TabsTrigger>
              <TabsTrigger value="telegram" disabled={!res.telegram_url}><Send />Telegram</TabsTrigger>
            </TabsList>
            <TabsContent value="web" className="space-y-3 pt-2">
              <CopyField value={chatUrl} />
              <Button asChild className="w-full"><a href={chatUrl} target="_blank" rel="noreferrer">Open customer chat <ExternalLink data-icon="inline-end" /></a></Button>
            </TabsContent>
            <TabsContent value="telegram" className="space-y-3 pt-2">
              {res.telegram_url ? <>
                <div className="flex items-center gap-4 rounded-xl border bg-muted/30 p-3">
                  <div className="rounded-lg bg-white p-2"><QRCodeSVG value={res.telegram_url} size={112} /></div>
                  <div className="text-sm text-muted-foreground">Scan with your phone, or open the link. The bot @{telegram?.username} picks up this chat and you reply in Telegram.</div>
                </div>
                <CopyField value={res.telegram_url} />
                <Button asChild className="w-full bg-telegram text-white hover:bg-telegram/90"><a href={res.telegram_url} target="_blank" rel="noreferrer"><Send data-icon="inline-start" />Open in Telegram</a></Button>
              </> : <div className="text-sm text-muted-foreground">Telegram is off. Set TELEGRAM_BOT on the API server.</div>}
            </TabsContent>
            <DialogFooter className="mt-2">
              <Button variant="outline" onClick={() => close(false)}>Close</Button>
              <Button variant="secondary" onClick={() => { close(false); nav(`/c/${res.conversation_id}`) }}>View in console <ArrowRight data-icon="inline-end" /></Button>
            </DialogFooter>
          </Tabs>
        )}
      </DialogContent>
    </Dialog>
  )
}

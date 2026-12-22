import { useQuery } from '@tanstack/react-query'
import { useState, type ReactNode } from 'react'
import { motion } from 'motion/react'
import { CheckCircle2, Clock, IndianRupee, PackageX, Send, Users } from 'lucide-react'
import { api, LANG_LABEL, REASON_LABEL } from '@/api'
import { ErrorState, PageHeader, Section, StatCard } from '@/components/domain'
import { Skeleton } from '@/components/ui/skeleton'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'

type Row = { key: string; contacted: number; replied: number; rescued: number; rescued_pct: number; rto: number; handoff: number }
type M = {
  totals: Record<string, number>
  time: Record<string, number | null>
  cost: Record<string, number | null>
  funnel: { stage: string; n: number }[]
  outcomes: Record<string, number>
  by_reason: Row[]; by_language: Row[]; by_brand: Row[]
  targets: Record<string, number>
}

const fmtMin = (m: number | null | undefined) => m == null ? '-' : m < 1 ? `${Math.round(m * 60)}s` : m < 120 ? `${m.toFixed(1)}m` : `${(m / 60).toFixed(1)}h`
// one hue, darkest = first stage (sequential magnitude)
const FUNNEL = ['var(--chart-1)', 'var(--chart-2)', 'var(--chart-3)', 'var(--chart-4)', 'var(--chart-5)']

function Tip({ x, y, children }: { x: number; y: number; children: ReactNode }) {
  return <div className="pointer-events-none fixed z-50 rounded-lg border bg-popover px-2.5 py-1.5 text-xs text-popover-foreground shadow-lg" style={{ left: x + 14, top: y + 14 }}>{children}</div>
}

function Funnel({ data }: { data: M['funnel'] }) {
  const [tip, setTip] = useState<{ x: number; y: number; i: number } | null>(null)
  const max = Math.max(1, ...data.map(d => d.n))
  return (
    <div className="space-y-2">
      {data.map((d, i) => (
        <div key={d.stage} className="grid grid-cols-[110px_1fr_64px] items-center gap-3 text-sm"
          onMouseMove={e => setTip({ x: e.clientX, y: e.clientY, i })} onMouseLeave={() => setTip(null)}>
          <span className="text-muted-foreground">{d.stage}</span>
          <div className="h-8 overflow-hidden rounded-r-md bg-muted/60">
            <motion.div className="h-full rounded-r-[4px]" initial={{ width: 0 }} animate={{ width: `${(d.n / max) * 100}%` }}
              transition={{ duration: 0.7, delay: i * 0.06, ease: [0.16, 1, 0.3, 1] }} style={{ background: FUNNEL[i] || FUNNEL[4], minWidth: d.n ? 3 : 0 }} />
          </div>
          <span className="text-right tabular">{d.n.toLocaleString()}</span>
        </div>
      ))}
      {tip && <Tip x={tip.x} y={tip.y}><b>{data[tip.i].stage}</b>: {data[tip.i].n}{tip.i > 0 && data[tip.i - 1].n ? ` · ${Math.round(data[tip.i].n / data[tip.i - 1].n * 100)}% of previous stage` : ''}</Tip>}
    </div>
  )
}

function Breakdown({ rows, label }: { rows: Row[]; label: (k: string) => string }) {
  const [tip, setTip] = useState<{ x: number; y: number; r: Row } | null>(null)
  return (
    <>
      <Table>
        <TableHeader><TableRow className="hover:bg-transparent">
          <TableHead className="h-8 text-xs" /><TableHead className="h-8 text-right text-xs">Contacted</TableHead><TableHead className="h-8 w-[42%] text-xs">Rescued</TableHead>
          <TableHead className="h-8 text-right text-xs">RTO</TableHead><TableHead className="h-8 text-right text-xs">Desk</TableHead>
        </TableRow></TableHeader>
        <TableBody>
          {rows.length === 0 && <TableRow><TableCell colSpan={5} className="py-4 text-center text-muted-foreground">No data yet</TableCell></TableRow>}
          {rows.map(r => (
            <TableRow key={r.key} onMouseMove={e => setTip({ x: e.clientX, y: e.clientY, r })} onMouseLeave={() => setTip(null)}>
              <TableCell className="font-medium">{label(r.key)}</TableCell>
              <TableCell className="text-right tabular">{r.contacted}</TableCell>
              <TableCell><div className="flex items-center gap-2"><div className="h-2 flex-1 overflow-hidden rounded-full bg-muted"><div className="h-full rounded-full bg-primary" style={{ width: `${r.rescued_pct}%` }} /></div><span className="w-11 text-right text-xs tabular">{r.rescued_pct}%</span></div></TableCell>
              <TableCell className="text-right tabular">{r.rto}</TableCell>
              <TableCell className="text-right tabular">{r.handoff}</TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
      {tip && <Tip x={tip.x} y={tip.y}><b>{label(tip.r.key)}</b>: {tip.r.rescued} rescued of {tip.r.contacted} contacted ({tip.r.replied} replied)</Tip>}
    </>
  )
}

function KV({ rows }: { rows: [ReactNode, ReactNode, string?][] }) {
  return (
    <dl className="divide-y text-sm">
      {rows.map(([k, v, cls], i) => <div key={i} className="flex items-center justify-between gap-3 py-2 first:pt-0 last:pb-0"><dt className="text-muted-foreground">{k}</dt><dd className={`tabular ${cls || ''}`}>{v}</dd></div>)}
    </dl>
  )
}

export default function Metrics() {
  const { data, error } = useQuery({ queryKey: ['metrics'], queryFn: () => api<M>('/api/ops/metrics'), refetchInterval: 20000 })
  if (error) return <ErrorState error={error} />
  if (!data) return <div className="space-y-4"><Skeleton className="h-12 w-72" /><div className="grid grid-cols-2 gap-3 xl:grid-cols-6">{Array.from({ length: 6 }).map((_, i) => <Skeleton key={i} className="h-32" />)}</div></div>
  const t = data.totals, c = data.cost, tg = data.targets
  const rtoPct = t.contacted ? Math.round((t.rto_confirmed / t.contacted) * 1000) / 10 : 0
  const perRescued = c.per_rescued_inr
  const ttr = data.time.median_ttr_min
  return (
    <div className="space-y-5">
      <PageHeader title="Metrics" description="Live from the conversation store. Targets come from the client brief and the kickoff call." />
      <div className="grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-6">
        <StatCard label="Contacted" value={t.contacted} icon={Users} sub={`${t.reply_rate_pct}% replied`} />
        <StatCard label="Resolved" value={t.resolved} icon={CheckCircle2} sub={`${t.handoffs} to desk · ${t.takeovers} takeovers`} />
        <StatCard label="Rescued" value={t.rescued_pct} decimals={t.rescued_pct % 1 ? 1 : 0} suffix="%" icon={Send} sub={`${t.rescued} of ${t.contacted} contacted`}
          tone={t.rescued_pct >= tg.reattempt_success_pct ? 'good' : undefined} target={{ pct: t.rescued_pct, label: `Target ${tg.reattempt_success_pct}%` }} />
        <StatCard label="RTO confirmed" value={rtoPct} decimals={rtoPct % 1 ? 1 : 0} suffix="%" icon={PackageX} sub={`Target under ${tg.rto_rate_pct}%`} tone={rtoPct < tg.rto_rate_pct ? 'good' : 'bad'}
          target={{ pct: (rtoPct / tg.rto_rate_pct) * 100, label: `${rtoPct}% of the ${tg.rto_rate_pct}% ceiling` }} />
        <StatCard label="Median time to resolve" value={null} display={fmtMin(ttr)} icon={Clock} sub={`p90 ${fmtMin(data.time.p90_ttr_min)} · target under 2h`} tone={(ttr ?? 0) < tg.median_ttr_min ? 'good' : 'bad'} />
        <StatCard label="₹ per rescued shipment" value={perRescued} decimals={2} prefix="₹" icon={IndianRupee} sub={`Finance bar ₹${c.finance_bar_inr}`}
          tone={perRescued != null && perRescued <= (c.finance_bar_inr ?? 10) ? 'good' : undefined} />
      </div>
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        <Section title="Funnel" description="Each stage as a share of the one before (hover)"><Funnel data={data.funnel} /></Section>
        <Section title="Cost and savings">
          <KV rows={[
            ['LLM spend (list-price equivalent)', `₹${c.llm_inr}`], ['Messaging channel', `₹${c.channel_inr}`],
            [<span className="font-medium text-foreground">Total</span>, <b>₹{c.total_inr}</b>], ['Per conversation', `₹${c.per_conversation_inr ?? '-'}`],
            ['RTO cost avoided (₹175 × rescued)', `₹${(c.rto_cost_avoided_inr ?? 0).toLocaleString('en-IN')}`, 'text-success-foreground font-medium'],
            ['Opt-outs · no reply · reminders', `${t.opt_outs} · ${t.no_reply} · ${t.reminders_sent}`],
          ]} />
          <p className="mt-3 text-xs text-muted-foreground">Rules and our own Laya classifier decide most turns for free. The LLM is called only when both abstain, and it gets PII-masked text.</p>
        </Section>
        <Section title="By failure reason" contentClassName="p-2"><Breakdown rows={data.by_reason} label={k => REASON_LABEL[k] || k} /></Section>
        <Section title="By language" contentClassName="p-2"><Breakdown rows={data.by_language} label={k => LANG_LABEL[k] || k} /></Section>
        <Section title="By brand" contentClassName="p-2"><Breakdown rows={data.by_brand} label={k => k} /></Section>
        <Section title="After the rescue" description="Read back from the TMS every few minutes">
          <KV rows={[
            ['Delivered after rescue', t.delivered_after_rescue ?? 0, 'text-success-foreground'],
            ['Went to RTO anyway', t.rto_after_rescue ?? 0],
            [<span className="font-medium text-foreground">Re-attempt success (target over {tg.reattempt_success_pct}%)</span>, <b>{t.reattempt_success_pct == null ? 'waiting for TMS' : `${t.reattempt_success_pct}%`}</b>],
            ['TMS mismatches flagged to the desk', t.tms_drift ?? 0, t.tms_drift ? 'text-destructive' : ''],
          ]} />
          <p className="mt-3 text-xs text-muted-foreground">A rescue only counts as a success once the courier actually delivers.</p>
        </Section>
        <Section title="Outcomes" className="lg:col-span-2">
          <div className="grid grid-cols-1 gap-x-8 sm:grid-cols-2 lg:grid-cols-3">
            {Object.entries(data.outcomes).sort((a, b) => b[1] - a[1]).map(([k, v]) => (
              <div key={k} className="flex items-center justify-between border-b py-2 text-sm"><span className="font-mono text-xs">{k.replace(/_/g, ' ')}</span><span className="tabular">{v}</span></div>))}
          </div>
        </Section>
      </div>
    </div>
  )
}

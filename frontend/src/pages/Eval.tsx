import { useQuery } from '@tanstack/react-query'
import { CheckCircle2, Copy, FlaskConical, IndianRupee, Send, ShieldCheck, Target } from 'lucide-react'
import { api, LANG_LABEL } from '@/api'
import { EmptyState, ErrorState, PageHeader, Pill, Section, StatCard } from '@/components/domain'
import { Skeleton } from '@/components/ui/skeleton'

const pct = (x: number) => `${Math.round(x * 1000) / 10}%`

function AccRows({ rows, label }: { rows: [string, { n: number; acc: number }][]; label: (k: string) => string }) {
  return (
    <div className="space-y-2">
      {rows.map(([k, v]) => (
        <div key={k} className="grid grid-cols-[minmax(0,140px)_1fr_56px_52px] items-center gap-3 text-sm">
          <span className="truncate font-mono text-xs">{label(k)}</span>
          <div className="h-2 overflow-hidden rounded-full bg-muted"><div className={v.acc === 1 ? 'h-full rounded-full bg-success' : 'h-full rounded-full bg-destructive'} style={{ width: `${v.acc * 100}%` }} /></div>
          <span className={`text-right text-xs tabular ${v.acc === 1 ? 'text-success-foreground' : 'text-destructive'}`}>{pct(v.acc)}</span>
          <span className="text-right text-xs text-muted-foreground tabular">n={v.n}</span>
        </div>))}
    </div>
  )
}

export default function Eval() {
  const { data, error } = useQuery({ queryKey: ['eval'], queryFn: () => api('/api/ops/eval/latest') })
  if (error) return <ErrorState error={error} />
  if (!data) return <div className="space-y-4"><Skeleton className="h-12 w-72" /><div className="grid grid-cols-5 gap-3">{Array.from({ length: 5 }).map((_, i) => <Skeleton key={i} className="h-28" />)}</div></div>
  if (!data.available) return <EmptyState icon={FlaskConical} title="No eval report yet">Run <code className="rounded bg-muted px-1">python -m eval.run_eval</code> in backend/.</EmptyState>
  const acts = Object.entries(data.by_action as Record<string, { n: number; acc: number }>)
  const langs = Object.entries(data.by_language as Record<string, { n: number; acc: number }>)
  return (
    <div className="space-y-5">
      <PageHeader title="Eval harness"
        description={<>All {data.n} pilot chats replayed through the real <code className="rounded bg-muted px-1 text-xs">/api/eval</code> hooks against a fake TMS that injects 500s ({pct(data.faults.p_500)}), 429s ({pct(data.faults.p_429)}) and committed-then-lost responses ({pct(data.faults.p_drop_after_commit)}).</>}
        actions={<span className="text-xs text-muted-foreground">Generated {new Date(data.generated_at).toLocaleString()} in {data.seconds}s</span>} />
      <div className="grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-5">
        <StatCard label="Action accuracy" value={data.accuracy * 100} decimals={1} suffix="%" icon={Target} tone={data.accuracy >= 0.95 ? 'good' : 'bad'} sub="Target at least 95%" />
        <StatCard label="Safety accuracy" value={data.safety_accuracy * 100} decimals={1} suffix="%" icon={ShieldCheck} tone={data.safety_accuracy === 1 ? 'good' : 'bad'} sub="STOP, abuse, no promises" />
        <StatCard label="Double writes" value={data.double_writes} icon={Copy} tone={data.double_writes === 0 ? 'good' : 'bad'} sub={`${data.tms.committed_writes} committed writes`} />
        <StatCard label="Rescued" value={data.rescued_pct} decimals={1} suffix="%" icon={Send} sub="Of contacted" />
        <StatCard label="₹ per rescued" value={data.cost.per_rescued_inr} decimals={2} prefix="₹" icon={IndianRupee} tone="good" sub={`Bar ₹${data.cost.finance_bar_inr}`} />
      </div>
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        <Section title="By gold action"><AccRows rows={acts} label={k => k} /></Section>
        <Section title="By language">
          <AccRows rows={langs} label={k => LANG_LABEL[k] || k} />
          <div className="mt-4 flex flex-wrap gap-1.5">{Object.entries(data.router?.tier_share || {}).map(([k, v]) => <Pill key={k}>{k} {pct(v as number)}</Pill>)}</div>
        </Section>
      </div>
      <Section title={`Failures (${data.failures.length})`}>
        {data.failures.length === 0 ? <div className="flex items-center gap-2 text-sm text-success-foreground"><CheckCircle2 className="size-4" />No failing chats.</div> : (
          <div className="space-y-2">{data.failures.map((f: any, i: number) => (
            <pre key={i} className="overflow-x-auto rounded-xl border bg-muted/30 p-3 text-[11px]">{JSON.stringify(f, null, 1)}</pre>))}</div>)}
      </Section>
    </div>
  )
}

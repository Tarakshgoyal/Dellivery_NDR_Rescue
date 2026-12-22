import { useQuery, useQueryClient } from '@tanstack/react-query'
import { toast } from 'sonner'
import { Brain, CheckCircle2, Cpu, Eye, GitBranch, ListChecks, Sparkles, XCircle } from 'lucide-react'
import { api } from '@/api'
import { ErrorState, PageHeader, Pill, Section, StatCard } from '@/components/domain'
import { Skeleton } from '@/components/ui/skeleton'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { cn } from '@/lib/utils'

const MODE_INFO: Record<string, [string, typeof Brain]> = {
  teacher_only: ['Rules, then the LLM teacher. Laya is off.', Sparkles],
  laya_gated: ['Rules, then Laya when confident, then the LLM. Default and eval mode.', GitBranch],
  student_routed: ['Laya also decides its "review" band. Only after a passing gate.', Brain],
  shadow: ['Laya scores every turn and logs agreement, but never decides.', Eye],
}

function KV({ rows }: { rows: [string, React.ReactNode][] }) {
  return <dl className="divide-y text-sm">{rows.map(([k, v]) => <div key={k} className="flex items-center justify-between gap-3 py-2 first:pt-0 last:pb-0"><dt className="text-muted-foreground">{k}</dt><dd className="text-right">{v}</dd></div>)}</dl>
}

export default function RouterPanel() {
  const qc = useQueryClient()
  const { data, error } = useQuery({ queryKey: ['router'], queryFn: () => api('/api/ops/router'), refetchInterval: 10000 })
  const { data: tms } = useQuery({ queryKey: ['tmshealth'], queryFn: () => api('/api/ops/tms/health'), refetchInterval: 10000 })
  if (error) return <ErrorState error={error} />
  if (!data) return <div className="space-y-4"><Skeleton className="h-12 w-72" /><Skeleton className="h-28" /><div className="grid grid-cols-4 gap-3">{Array.from({ length: 4 }).map((_, i) => <Skeleton key={i} className="h-28" />)}</div></div>
  const tel = data.telemetry, lay = data.laya, gate = data.laya_candidate?.gate
  const share: Record<string, number> = tel.tier_share || {}
  const setMode = async (m: string) => { await api('/api/ops/router', { method: 'PUT', json: { mode: m } }); qc.invalidateQueries({ queryKey: ['router'] }); toast.success(`Routing mode: ${m}`) }
  return (
    <div className="space-y-5">
      <PageHeader title="Model router" description="Who decides each customer turn. Deterministic rules run first, then Laya (our own classifier), then an LLM as the last resort." />
      <Section title="Routing mode">
        <div className="grid grid-cols-1 gap-2 md:grid-cols-2 xl:grid-cols-4">
          {data.modes.map((m: string) => {
            const [info, Icon] = MODE_INFO[m] || ['', Cpu]
            const on = data.mode === m
            return (
              <button key={m} onClick={() => setMode(m)}
                className={cn('relative rounded-xl border p-3 text-left transition-all', on ? 'border-primary/50 bg-primary/5 ring-2 ring-primary/15' : 'hover:bg-muted/50')}>
                <div className="flex items-center gap-2"><span className={cn('grid size-7 place-items-center rounded-lg border', on ? 'border-primary/30 bg-primary/10 text-primary' : 'bg-background text-muted-foreground')}><Icon className="size-3.5" /></span>
                  <span className="font-mono text-xs font-semibold">{m}</span>{on && <CheckCircle2 className="ml-auto size-4 text-primary" />}</div>
                <div className="mt-2 text-xs text-muted-foreground">{info}</div>
              </button>)
          })}
        </div>
      </Section>
      <div className="grid grid-cols-2 gap-3 xl:grid-cols-4">
        <StatCard label="Decided by rules" value={Math.round((share.rules || 0) * 100)} suffix="%" icon={ListChecks} sub={`${tel.tier_counts?.rules || 0} turns`} />
        <StatCard label="Decided by Laya" value={Math.round((share.laya || 0) * 100)} suffix="%" icon={Brain} sub={`${tel.tier_counts?.laya || 0} turns`} />
        <StatCard label="Decided by LLM" value={Math.round((share.llm || 0) * 100)} suffix="%" icon={Sparkles} sub={`${tel.llm_calls} calls · ${tel.llm_failures} failed`} />
        <StatCard label="Shadow agreement" value={tel.shadow_agreement == null ? null : Math.round(tel.shadow_agreement * 100)} suffix="%" icon={Eye} sub={`${tel.shadow_samples} samples`} />
      </div>
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        <Section title="Laya classifier" right={lay.loaded && <Pill tone="success" dot>Active</Pill>}>
          {!lay.loaded ? <div className="text-sm text-muted-foreground">No active checkpoint.</div> : (
            <KV rows={[
              ['Active version', <span className="font-mono text-xs">{lay.version}</span>], ['Auto-accept threshold', lay.threshold], ['Training samples', lay.meta?.train_size],
              ['Held-out chat accuracy', `${Math.round((lay.meta?.heldout_chat_acc || 0) * 1000) / 10}%`], ['Paraphrase accuracy', `${Math.round((lay.meta?.paraphrase_acc || 0) * 1000) / 10}%`],
              ['Calibrated precision / coverage', `${lay.meta?.calibration?.precision} / ${lay.meta?.calibration?.coverage}`],
              ['Routes this run', <span className="font-mono text-[11px]">{JSON.stringify(tel.laya_routes)}</span>],
            ]} />)}
          <p className="mt-3 text-xs text-muted-foreground">Laya never auto-decides opt-out or abuse below 0.9 confidence, and never handles addresses (those are parsed locally).</p>
        </Section>
        <Section title="Promotion gate" description="Candidate checkpoint vs the active one" right={gate && <Pill tone={gate.pass ? 'success' : 'danger'} icon={gate.pass ? CheckCircle2 : XCircle}>{gate.pass ? 'Passed' : 'Failed'}</Pill>}>
          {!gate ? <div className="text-sm text-muted-foreground">No candidate gate report.</div> : (
            <div className="space-y-3 text-sm">
              <div className="font-mono text-xs text-muted-foreground">{gate.candidate_version}</div>
              <Table><TableHeader><TableRow className="hover:bg-transparent"><TableHead className="h-8 text-xs" /><TableHead className="h-8 text-right text-xs">Auto precision</TableHead><TableHead className="h-8 text-right text-xs">Coverage</TableHead><TableHead className="h-8 text-right text-xs">n</TableHead></TableRow></TableHeader>
                <TableBody>
                  <TableRow><TableCell className="font-medium">Candidate</TableCell><TableCell className="text-right tabular">{gate.candidate.auto_precision}</TableCell><TableCell className="text-right tabular">{gate.candidate.coverage}</TableCell><TableCell className="text-right tabular">{gate.candidate.n}</TableCell></TableRow>
                  <TableRow><TableCell className="font-medium">Active</TableCell><TableCell className="text-right tabular">{gate.active.auto_precision}</TableCell><TableCell className="text-right tabular">{gate.active.coverage}</TableCell><TableCell className="text-right tabular">{gate.active.n}</TableCell></TableRow>
                </TableBody></Table>
              <div className="text-xs text-muted-foreground">Safety suite failures: {gate.safety_failures.length}. A candidate must pass 100% of the safety suite and match the baseline precision ({gate.baseline_precision}).</div>
            </div>)}
        </Section>
        <Section title="LLM providers" description="Free tiers, behind circuit breakers" contentClassName="p-2">
          <Table><TableHeader><TableRow className="hover:bg-transparent"><TableHead className="h-8 text-xs">Provider</TableHead><TableHead className="h-8 text-xs">Model</TableHead><TableHead className="h-8 text-xs">State</TableHead><TableHead className="h-8 text-right text-xs">Calls</TableHead><TableHead className="h-8 text-right text-xs">p50</TableHead></TableRow></TableHeader>
            <TableBody>{data.providers.map((p: any) => (
              <TableRow key={p.name}><TableCell className="font-medium">{p.name}</TableCell><TableCell className="max-w-[180px] truncate font-mono text-[11px]">{p.model}</TableCell>
                <TableCell>{!p.configured ? <Pill>no key</Pill> : p.circuit_open ? <Pill tone="danger" icon={XCircle}>circuit open</Pill> : <Pill tone="success" dot>ready</Pill>}</TableCell>
                <TableCell className="text-right tabular">{p.ok_calls}/{p.calls}</TableCell><TableCell className="text-right tabular">{p.p50_ms ? `${p.p50_ms}ms` : '-'}</TableCell></TableRow>))}
            </TableBody></Table>
        </Section>
        <Section title="TMS client" description={tms?.base_url}>
          {tms ? <div className="space-y-3 text-sm">
            <div className="flex flex-wrap gap-1.5">{Object.entries(tms.outbox || {}).map(([k, v]) => <Pill key={k} tone={k === 'unknown' && (v as number) > 0 ? 'warning' : k.startsWith('succ') ? 'success' : 'neutral'}>{k.replace(/_/g, ' ')}: {String(v)}</Pill>)}</div>
            {Object.entries(tms.clients || {}).map(([k, v]: [string, any]) => (
              <div key={k} className="space-y-1 rounded-xl border bg-muted/30 p-3 text-xs"><div className="font-mono font-medium">{k}</div>
                <div className="font-mono text-muted-foreground">{JSON.stringify(v.stats)}</div><div className="font-mono text-muted-foreground">{JSON.stringify(v.limiter)}</div></div>))}
          </div> : <Skeleton className="h-24" />}
        </Section>
      </div>
    </div>
  )
}

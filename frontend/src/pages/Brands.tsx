import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { toast } from 'sonner'
import { Building2, Loader2, ShieldBan } from 'lucide-react'
import { api, LANG_LABEL } from '@/api'
import { ErrorState, PageHeader } from '@/components/domain'
import { SpotlightCard } from '@/components/fx'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Switch } from '@/components/ui/switch'
import { Skeleton } from '@/components/ui/skeleton'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { cn } from '@/lib/utils'

type Cfg = { tone?: string; allowed_actions?: string[]; languages?: string[]; ops_contact?: string; reminder_after_min?: number }
const ACTIONS = ['reattempt', 'address', 'payment-mode', 'rto']
const ACTION_LABEL: Record<string, [string, string]> = {
  reattempt: ['Re-attempt', 'Book a new delivery slot'], address: ['Address update', 'Fix the address, with pincode check'],
  'payment-mode': ['Prepaid switch', 'Send a payment link instead of cash'], rto: ['Return (RTO)', 'Cancel and send back on request'],
}

function BrandCard({ name, cfg }: { name: string; cfg: Cfg }) {
  const qc = useQueryClient()
  const [c, setC] = useState<Cfg>(cfg)
  const [saving, setSaving] = useState(false)
  const dirty = JSON.stringify(c) !== JSON.stringify(cfg)
  const toggle = (k: 'allowed_actions' | 'languages', v: string) => {
    const cur = new Set(c[k] || (k === 'allowed_actions' ? ACTIONS : []))
    if (cur.has(v)) cur.delete(v)
    else cur.add(v)
    setC({ ...c, [k]: [...cur] })
  }
  const actions = c.allowed_actions || ACTIONS
  return (
    <SpotlightCard className="flex flex-col">
      <div className="flex items-center gap-3 border-b p-4">
        <span className="grid size-10 place-items-center rounded-xl bg-gradient-to-br from-primary/15 to-human/15 text-base font-semibold text-primary">{name[0]}</span>
        <div className="min-w-0 flex-1"><div className="truncate font-semibold">{name}</div><div className="text-xs text-muted-foreground">{actions.length} of {ACTIONS.length} resolutions · {(c.languages || []).length} languages</div></div>
        {dirty && <span className="rounded-full bg-warning/15 px-2 py-0.5 text-[11px] font-medium text-warning-foreground">Unsaved</span>}
      </div>
      <div className="flex-1 space-y-4 p-4">
        <div className="space-y-1.5">
          <Label className="text-xs text-muted-foreground">Tone</Label>
          <Select value={c.tone || 'friendly'} onValueChange={v => setC({ ...c, tone: v })}>
            <SelectTrigger className="w-full"><SelectValue /></SelectTrigger>
            <SelectContent><SelectItem value="friendly">Friendly</SelectItem><SelectItem value="formal">Formal</SelectItem></SelectContent>
          </Select>
        </div>
        <div className="space-y-1">
          <Label className="text-xs text-muted-foreground">Allowed resolutions</Label>
          <div className="divide-y rounded-lg border">
            {ACTIONS.map(a => (
              <label key={a} className="flex cursor-pointer items-center justify-between gap-3 px-3 py-2">
                <div><div className="text-sm font-medium">{ACTION_LABEL[a][0]}</div><div className="text-xs text-muted-foreground">{ACTION_LABEL[a][1]}</div></div>
                <Switch checked={actions.includes(a)} onCheckedChange={() => toggle('allowed_actions', a)} />
              </label>))}
          </div>
        </div>
        <div className="space-y-1.5">
          <Label className="text-xs text-muted-foreground">Languages</Label>
          <div className="flex flex-wrap gap-1.5">
            {Object.entries(LANG_LABEL).map(([k, l]) => {
              const on = (c.languages || []).includes(k)
              return <button key={k} type="button" onClick={() => toggle('languages', k)} aria-pressed={on}
                className={cn('h-7 rounded-full border px-3 text-xs font-medium transition-colors', on ? 'border-primary/30 bg-primary/10 text-primary' : 'text-muted-foreground hover:bg-muted')}>{l}</button>
            })}
          </div>
        </div>
        <div className="grid grid-cols-2 gap-3">
          <div className="space-y-1.5"><Label className="text-xs text-muted-foreground">Ops contact</Label><Input value={c.ops_contact || ''} onChange={e => setC({ ...c, ops_contact: e.target.value })} /></div>
          <div className="space-y-1.5"><Label className="text-xs text-muted-foreground">Reminder after (min)</Label><Input type="number" value={c.reminder_after_min ?? 30} onChange={e => setC({ ...c, reminder_after_min: Number(e.target.value) })} /></div>
        </div>
      </div>
      <div className="flex justify-end gap-2 border-t p-3">
        <Button variant="ghost" disabled={!dirty} onClick={() => setC(cfg)}>Reset</Button>
        <Button disabled={!dirty || saving} onClick={async () => {
          setSaving(true)
          try { await api(`/api/ops/brands/${encodeURIComponent(name)}`, { method: 'PUT', json: c }); toast.success(`${name} saved`); qc.invalidateQueries({ queryKey: ['brands'] }) }
          catch (e) { toast.error((e as Error).message) }
          setSaving(false)
        }}>{saving && <Loader2 className="animate-spin" data-icon="inline-start" />}Save changes</Button>
      </div>
    </SpotlightCard>
  )
}

export default function Brands() {
  const { data, error } = useQuery({ queryKey: ['brands'], queryFn: () => api<{ brands: Record<string, Cfg>; default: Cfg }>('/api/ops/brands') })
  if (error) return <ErrorState error={error} />
  return (
    <div className="space-y-5">
      <PageHeader title="Brands" description="Per-brand tone, resolutions and languages. A disabled resolution is never offered; those customers are routed to the desk instead." />
      <div className="flex items-center gap-3 rounded-xl border bg-muted/30 px-4 py-2.5 text-sm text-muted-foreground">
        <ShieldBan className="size-4 shrink-0" />Refunds, discounts and free delivery can't be enabled for any brand. Every outbound message, bot or desk, passes a promise filter.
      </div>
      {!data ? <div className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-3">{Array.from({ length: 3 }).map((_, i) => <Skeleton key={i} className="h-[460px]" />)}</div> : (
        Object.keys(data.brands).length === 0
          ? <div className="flex flex-col items-center gap-2 py-16 text-sm text-muted-foreground"><Building2 className="size-6" />No brands configured</div>
          : <div className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-3">{Object.entries(data.brands).map(([n, c]) => <BrandCard key={n} name={n} cfg={c} />)}</div>)}
    </div>
  )
}

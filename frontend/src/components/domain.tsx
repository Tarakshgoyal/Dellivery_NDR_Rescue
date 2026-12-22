import type { LucideIcon } from 'lucide-react'
import {
  AlertTriangle, Ban, Banknote, Bot, CalendarClock, CheckCircle2, CircleDot, Globe, Hand, HelpCircle, Inbox, MapPinOff, MessageCircle,
  PhoneCall, PhoneOff, Send, ShieldAlert, UserRound, XCircle,
} from 'lucide-react'
import type { ReactNode } from 'react'
import { LANG_LABEL, REASON_LABEL } from '@/api'
import { CountUp, SpotlightCard } from '@/components/fx'
import { Badge } from '@/components/ui/badge'
import { Card, CardAction, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip'
import { cn } from '@/lib/utils'

type Tone = 'neutral' | 'primary' | 'success' | 'warning' | 'danger' | 'human'
const TONE: Record<Tone, string> = {
  neutral: 'border-border bg-muted/60 text-muted-foreground [&_.dot]:bg-muted-foreground/60',
  primary: 'border-primary/20 bg-primary/8 text-primary [&_.dot]:bg-primary',
  success: 'border-success/25 bg-success/10 text-success-foreground [&_.dot]:bg-success',
  warning: 'border-warning/35 bg-warning/12 text-warning-foreground [&_.dot]:bg-warning',
  danger: 'border-destructive/25 bg-destructive/8 text-destructive [&_.dot]:bg-destructive',
  human: 'border-human/25 bg-human/10 text-human [&_.dot]:bg-human',
}

/** Untitled-UI style pill: tinted background, hairline border, leading dot or icon. */
export function Pill({ tone = 'neutral', icon: Icon, dot, children, className, title }:
  { tone?: Tone; icon?: LucideIcon; dot?: boolean; children: ReactNode; className?: string; title?: string }) {
  return (
    <Badge variant="outline" title={title} className={cn('h-6 gap-1.5 rounded-full px-2 font-medium', TONE[tone], className)}>
      {dot && <span className="dot size-1.5 rounded-full" />}
      {Icon && <Icon className="size-3" />}
      {children}
    </Badge>
  )
}

const STATUS: Record<string, { label: string; tone: Tone; icon?: LucideIcon }> = {
  opened: { label: 'Awaiting reply', tone: 'neutral' },
  collecting: { label: 'In conversation', tone: 'primary' },
  confirming: { label: 'Confirming', tone: 'primary', icon: HelpCircle },
  resolved: { label: 'Resolved', tone: 'success', icon: CheckCircle2 },
  opted_out: { label: 'Opted out', tone: 'neutral', icon: Ban },
  closed_abuse: { label: 'Closed (abuse)', tone: 'warning', icon: ShieldAlert },
  handoff: { label: 'Needs human', tone: 'danger', icon: Hand },
}

export function StatusBadge({ status, mode }: { status: string; mode?: string }) {
  if (mode === 'human') return <Pill tone="human" icon={UserRound}>Desk</Pill>
  const s = STATUS[status] || { label: status, tone: 'neutral' as Tone }
  return <Pill tone={s.tone} icon={s.icon} dot={!s.icon}>{s.label}</Pill>
}

export function OutcomeChip({ outcome }: { outcome: string | null }) {
  if (!outcome) return <span className="text-xs text-muted-foreground">-</span>
  const rescued = /reattempt|address|prepaid/.test(outcome)
  const rto = /rto/.test(outcome)
  return (
    <Pill tone={rescued ? 'success' : rto ? 'warning' : 'neutral'} icon={rescued ? CheckCircle2 : rto ? XCircle : undefined} className="font-mono text-[11px]">
      {outcome.replace(/_/g, ' ').replace(/\+/g, ' + ')}
    </Pill>
  )
}

export const REASON_ICON: Record<string, LucideIcon> = {
  CUSTOMER_NOT_REACHABLE: PhoneOff, ADDRESS_ISSUE: MapPinOff, FUTURE_DELIVERY_REQUESTED: CalendarClock, CUSTOMER_REFUSED: Ban, COD_NOT_READY: Banknote,
}
export function Reason({ code }: { code: string }) {
  const Icon = REASON_ICON[code] || CircleDot
  return <span className="inline-flex items-center gap-1.5 text-xs text-muted-foreground"><Icon className="size-3.5 shrink-0" />{REASON_LABEL[code] || code}</span>
}

export const Lang = ({ code }: { code: string }) => (
  <span className="inline-flex h-5 items-center rounded-md border bg-background px-1.5 text-[11px] font-medium text-foreground/80">{LANG_LABEL[code] || code}</span>
)

/** Where the customer is talking to us. */
export function Channel({ channel, voice, className }: { channel?: string; voice?: string; className?: string }) {
  const tg = channel === 'telegram'
  const onCall = voice === 'ringing' || voice === 'in_call'
  const Icon = onCall ? PhoneCall : tg ? Send : channel === 'eval' ? Bot : MessageCircle
  const label = onCall ? 'Voice call' : tg ? 'Telegram' : 'Web chat'
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <span className={cn('inline-grid size-6 place-items-center rounded-md border bg-background', tg ? 'text-telegram' : onCall ? 'text-success' : 'text-muted-foreground', className)}>
          <Icon className="size-3.5" />
        </span>
      </TooltipTrigger>
      <TooltipContent>{label}</TooltipContent>
    </Tooltip>
  )
}

/** Metric card: icon tile, animated value, context line, optional progress toward a target. */
export function StatCard({ label, value, decimals = 0, prefix, suffix, sub, tone, icon: Icon, target, display }: {
  label: string; value: number | null | undefined; decimals?: number; prefix?: string; suffix?: string; sub?: ReactNode
  tone?: 'good' | 'bad'; icon?: LucideIcon; target?: { pct: number; label: string }; display?: string
}) {
  return (
    <SpotlightCard className="p-4">
      <div className="flex items-start justify-between gap-2">
        <div className="text-[13px] font-medium text-muted-foreground">{label}</div>
        {Icon && <span className="grid size-8 place-items-center rounded-lg border bg-background text-muted-foreground shadow-xs"><Icon className="size-4" /></span>}
      </div>
      <div className="mt-1 text-[28px] font-semibold leading-tight tracking-tight">
        {display ?? (value == null ? '-' : <CountUp value={value} decimals={decimals} prefix={prefix} suffix={suffix} />)}
      </div>
      {sub && <div className={cn('mt-1 text-xs', tone === 'good' ? 'text-success-foreground' : tone === 'bad' ? 'text-destructive' : 'text-muted-foreground')}>{sub}</div>}
      {target && (
        <div className="mt-3">
          <div className="h-1.5 overflow-hidden rounded-full bg-muted">
            <div className={cn('h-full rounded-full transition-[width] duration-700', tone === 'bad' ? 'bg-destructive' : 'bg-primary')} style={{ width: `${Math.max(0, Math.min(100, target.pct))}%` }} />
          </div>
          <div className="mt-1 text-[11px] text-muted-foreground">{target.label}</div>
        </div>
      )}
    </SpotlightCard>
  )
}

export function Section({ title, description, right, children, className, contentClassName }:
  { title: ReactNode; description?: ReactNode; right?: ReactNode; children: ReactNode; className?: string; contentClassName?: string }) {
  return (
    <Card className={cn('gap-0 py-0', className)}>
      <CardHeader className="border-b px-4 py-3 [.border-b]:pb-3">
        <CardTitle className="text-sm">{title}</CardTitle>
        {description && <CardDescription className="text-xs">{description}</CardDescription>}
        {right && <CardAction className="self-center">{right}</CardAction>}
      </CardHeader>
      <CardContent className={cn('p-4', contentClassName)}>{children}</CardContent>
    </Card>
  )
}

export function PageHeader({ title, description, actions, eyebrow }: { title: ReactNode; description?: ReactNode; actions?: ReactNode; eyebrow?: ReactNode }) {
  return (
    <div className="flex flex-wrap items-end justify-between gap-3">
      <div className="min-w-0">
        {eyebrow && <div className="mb-1 text-xs font-medium text-muted-foreground">{eyebrow}</div>}
        <h1 className="text-2xl font-semibold tracking-tight">{title}</h1>
        {description && <p className="mt-1 max-w-2xl text-sm text-muted-foreground">{description}</p>}
      </div>
      {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
    </div>
  )
}

export function EmptyState({ icon: Icon = Inbox, title, children }: { icon?: LucideIcon; title: string; children?: ReactNode }) {
  return (
    <div className="flex flex-col items-center gap-2 px-6 py-12 text-center">
      <span className="grid size-11 place-items-center rounded-xl border bg-background shadow-xs"><Icon className="size-5 text-muted-foreground" /></span>
      <div className="text-sm font-medium">{title}</div>
      {children && <div className="max-w-sm text-sm text-muted-foreground">{children}</div>}
    </div>
  )
}

export function ErrorState({ error }: { error: unknown }) {
  return (
    <Card className="flex-row items-center gap-3 border-destructive/30 bg-destructive/5 p-4 text-sm text-destructive">
      <AlertTriangle className="size-4 shrink-0" /> {(error as Error)?.message || 'Something went wrong'}
    </Card>
  )
}

export const WebIcon = Globe

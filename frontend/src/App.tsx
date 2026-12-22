import { NavLink, Route, Routes, useLocation, useNavigate } from 'react-router-dom'
import { useEffect, useState, type ReactNode } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useTheme } from 'next-themes'
import {
  ArrowRight, BarChart3, Building2, ChevronsUpDown, FlaskConical, Inbox, KeyRound, Laptop, Loader2, LogOut, Menu, Moon, Network, Search, Send, Sun,
} from 'lucide-react'
import Queue from './pages/Queue'
import Conversation from './pages/Conversation'
import Metrics from './pages/Metrics'
import Brands from './pages/Brands'
import RouterPanel from './pages/RouterPanel'
import Eval from './pages/Eval'
import CustomerChat from './chat/CustomerChat'
import { AGENT_KEY, agentName, api, ApiError, AUTH_EVENT, ConvSummary, TOKEN_KEY } from './api'
import { useOpsStream } from './hooks'
import { Aurora, FadeUp, PulseDot, ShinyText } from '@/components/fx'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Avatar, AvatarFallback } from '@/components/ui/avatar'
import { Separator } from '@/components/ui/separator'
import { Sheet, SheetContent, SheetTitle } from '@/components/ui/sheet'
import {
  DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuLabel, DropdownMenuRadioGroup, DropdownMenuRadioItem, DropdownMenuSeparator,
  DropdownMenuSub, DropdownMenuSubContent, DropdownMenuSubTrigger, DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import { CommandDialog, CommandEmpty, CommandGroup, CommandInput, CommandItem, CommandList, CommandShortcut } from '@/components/ui/command'
import { Channel, ErrorState, StatusBadge } from '@/components/domain'
import { cn } from '@/lib/utils'

const NAV = [
  { to: '/', label: 'Live queue', icon: Inbox },
  { to: '/metrics', label: 'Metrics', icon: BarChart3 },
  { to: '/brands', label: 'Brands', icon: Building2 },
  { to: '/router', label: 'Model router', icon: Network },
  { to: '/eval', label: 'Eval', icon: FlaskConical },
] as const

export type Session = {
  ok: boolean; auth_required: boolean; eval_hooks: boolean
  quiet_hours: { enabled: boolean; start_hour: number; end_hour: number; active: boolean; resumes_at: string | null }
  telegram?: { enabled: boolean; username: string | null }
}

const initials = (n: string) => n.split(/\s+/).map(p => p[0]).join('').slice(0, 2).toUpperCase() || 'OP'

function Logo({ className }: { className?: string }) {
  return (
    <div className={cn('grid size-8 place-items-center rounded-lg bg-gradient-to-br from-primary to-[oklch(0.5_0.2_285)] text-primary-foreground shadow-sm ring-1 ring-white/20', className)}>
      <svg viewBox="0 0 24 24" className="size-4.5" fill="none" stroke="currentColor" strokeWidth="2.6" strokeLinecap="round" strokeLinejoin="round"><path d="M5 12.5l4.5 4.5L19 7.5" /></svg>
    </div>
  )
}

// ------------------------------------------------------------------ sign-in
function Login({ onDone }: { onDone: () => void }) {
  const [token, setToken] = useState('')
  const [err, setErr] = useState('')
  const [busy, setBusy] = useState(false)
  const [agent, setAgent] = useState(agentName() === 'ops-desk' ? '' : agentName())
  const info = useQuery({ queryKey: ['auth-info'], queryFn: () => api<{ reviewer_access: boolean }>('/api/auth/info'), retry: 1 })
  const reviewer = !!info.data?.reviewer_access
  const enter = async (fn: () => Promise<void>, failMsg: string) => {
    setBusy(true); setErr('')
    try { await fn(); await api('/api/ops/session'); onDone() } catch { setErr(failMsg); localStorage.removeItem(TOKEN_KEY) } finally { setBusy(false) }
  }
  const submit = () => enter(async () => {
    localStorage.setItem(TOKEN_KEY, token.trim())
    localStorage.setItem(AGENT_KEY, agent.trim() || 'ops-desk')
  }, 'That access token was not accepted.')
  const asReviewer = () => enter(async () => {
    const r = await api<{ token: string }>('/api/auth/reviewer', { method: 'POST' })
    localStorage.setItem(TOKEN_KEY, r.token)
    localStorage.setItem(AGENT_KEY, agent.trim() || 'reviewer')
  }, 'Reviewer access is not available right now.')

  return (
    <div className="relative grid min-h-screen place-items-center overflow-hidden bg-background p-4">
      <Aurora />
      <FadeUp className="relative w-full max-w-[400px]">
        <div className="mb-6 flex flex-col items-center text-center">
          <Logo className="size-11 rounded-xl" />
          <h1 className="mt-4 text-2xl font-semibold tracking-tight"><ShinyText>Dellivery NDR Rescue</ShinyText></h1>
          <p className="mt-1 text-sm text-muted-foreground">Ops console for failed cash-on-delivery shipments</p>
        </div>
        <form className="space-y-4 rounded-2xl border bg-card/80 p-6 shadow-xl shadow-black/5 backdrop-blur-xl" onSubmit={e => { e.preventDefault(); submit() }}>
          <div className="space-y-1.5">
            <Label htmlFor="agent">Your name</Label>
            <Input id="agent" placeholder="Shown on takeovers and notes" value={agent} onChange={e => setAgent(e.target.value)} />
          </div>
          {reviewer && <>
            <Button type="button" size="lg" className="w-full" disabled={busy} onClick={asReviewer}>Continue as reviewer <ArrowRight data-icon="inline-end" /></Button>
            <p className="-mt-1 text-center text-xs text-muted-foreground">Demo deploy: full console access, no token needed.</p>
            <div className="flex items-center gap-3 text-xs text-muted-foreground"><Separator className="flex-1" />or use the desk token<Separator className="flex-1" /></div>
          </>}
          <div className="space-y-1.5">
            <Label htmlFor="token">Desk access token</Label>
            <div className="relative">
              <KeyRound className="pointer-events-none absolute left-2.5 top-1/2 size-4 -translate-y-1/2 text-muted-foreground" />
              <Input id="token" type="password" className="pl-8" autoComplete="current-password" value={token} onChange={e => setToken(e.target.value)} autoFocus={!reviewer} />
            </div>
          </div>
          {err && <div className="rounded-lg border border-destructive/30 bg-destructive/5 px-3 py-2 text-sm text-destructive">{err}</div>}
          <Button type="submit" size="lg" variant={reviewer ? 'outline' : 'default'} className="w-full" disabled={busy || !token.trim()}>Sign in</Button>
          <p className="text-center text-xs text-muted-foreground">The token is set by your admin as OPS_TOKEN on the API server.</p>
        </form>
      </FadeUp>
    </div>
  )
}

// ------------------------------------------------------------------ shell
function useNeedsHuman() {
  const { data } = useQuery({ queryKey: ['convs', 'title'], queryFn: () => api<{ facets: any }>('/api/ops/conversations?limit=1'), refetchInterval: 20000 })
  const n: number = data?.facets?.needs_human?.true || 0
  useEffect(() => { document.title = `${n ? `(${n}) ` : ''}Dellivery NDR Rescue · Ops` }, [n])
  return n
}

function Shell() {
  const qc = useQueryClient()
  const [locked, setLocked] = useState(false)
  const [hasToken, setHasToken] = useState(() => !!localStorage.getItem(TOKEN_KEY))
  // public endpoint: tells us whether a token is needed before we call anything protected
  const info = useQuery({ queryKey: ['auth-info'], queryFn: () => api<{ auth_required: boolean; reviewer_access: boolean }>('/api/auth/info'), retry: 1 })
  const tokenMissing = !hasToken && info.data?.auth_required === true
  const session = useQuery({
    queryKey: ['session'], queryFn: () => api<Session>('/api/ops/session'), retry: false, refetchInterval: 60000,
    enabled: info.isSuccess && !tokenMissing,
  })
  useEffect(() => {
    const on = () => setLocked(true)
    window.addEventListener(AUTH_EVENT, on)
    return () => window.removeEventListener(AUTH_EVENT, on)
  }, [])
  const needLogin = locked || tokenMissing || (session.error instanceof ApiError && session.error.status === 401)
  if (needLogin) return <Login onDone={() => { setLocked(false); setHasToken(true); qc.invalidateQueries() }} />
  if (info.error) return <div className="grid h-screen place-items-center p-6"><ErrorState error={info.error} /></div>
  // mount the console (and its data queries) only once the session is confirmed: no 401 burst on load
  if (!session.isSuccess) return <div className="grid h-screen place-items-center"><Loader2 className="size-5 animate-spin text-muted-foreground" /></div>
  return <Console session={session.data} />
}

function NavItems({ human, onNavigate }: { human: number; onNavigate?: () => void }) {
  return (
    <nav className="space-y-0.5">
      {NAV.map(({ to, label, icon: Icon }) => (
        <NavLink key={to} to={to} end={to === '/'} onClick={onNavigate}
          className={({ isActive }) => cn('group flex h-9 items-center gap-2.5 rounded-lg px-2.5 text-sm font-medium transition-colors',
            isActive ? 'bg-sidebar-accent text-sidebar-accent-foreground' : 'text-muted-foreground hover:bg-sidebar-accent/60 hover:text-foreground')}>
          <Icon className="size-4" />
          <span className="flex-1">{label}</span>
          {to === '/' && human > 0 && <span className="grid h-5 min-w-5 place-items-center rounded-full bg-destructive px-1.5 text-[11px] font-semibold text-white">{human}</span>}
        </NavLink>
      ))}
    </nav>
  )
}

function SidebarBody({ session, human, onNavigate }: { session?: Session; human: number; onNavigate?: () => void }) {
  const tg = session?.telegram
  return (
    <div className="flex h-full flex-col gap-4 p-3">
      <div className="flex items-center gap-2.5 px-1.5 pt-1">
        <Logo />
        <div className="min-w-0">
          <div className="truncate text-sm font-semibold leading-tight">Dellivery</div>
          <div className="truncate text-xs text-muted-foreground">NDR Rescue · Ops</div>
        </div>
      </div>
      <div>
        <div className="mb-1.5 px-2.5 text-[11px] font-medium uppercase tracking-wider text-muted-foreground/80">Workspace</div>
        <NavItems human={human} onNavigate={onNavigate} />
      </div>
      <div className="mt-auto space-y-2">
        <div className="rounded-xl border bg-card p-3 text-xs shadow-xs">
          <div className="mb-2 font-medium">Channels</div>
          <div className="flex items-center justify-between py-0.5"><span className="text-muted-foreground">Web chat</span><span className="flex items-center gap-1.5 text-success-foreground"><PulseDot className="size-1.5 text-success" />Live</span></div>
          <div className="flex items-center justify-between py-0.5">
            <span className="flex items-center gap-1 text-muted-foreground"><Send className="size-3 text-telegram" />Telegram</span>
            {tg?.enabled
              ? <a href={`https://t.me/${tg.username}`} target="_blank" rel="noreferrer" className="flex items-center gap-1.5 text-success-foreground hover:underline"><PulseDot className="size-1.5 text-success" />@{tg.username?.slice(0, 14)}{(tg.username?.length || 0) > 14 && '…'}</a>
              : <span className="text-muted-foreground">Off</span>}
          </div>
          <div className="flex items-center justify-between py-0.5"><span className="text-muted-foreground">Eval hooks</span><span className={session?.eval_hooks ? 'text-success-foreground' : 'text-muted-foreground'}>{session?.eval_hooks ? 'On' : 'Off'}</span></div>
        </div>
      </div>
    </div>
  )
}

function UserMenu({ session }: { session?: Session }) {
  const [agent, setAgent] = useState(agentName())
  const [editing, setEditing] = useState(false)
  const { theme, setTheme } = useTheme()
  const save = (v: string) => { setAgent(v); localStorage.setItem(AGENT_KEY, v || 'ops-desk') }
  if (editing) return (
    <form onSubmit={e => { e.preventDefault(); setEditing(false) }} className="flex items-center gap-1">
      <Input autoFocus className="h-8 w-36" value={agent} onChange={e => save(e.target.value)} onBlur={() => setEditing(false)} />
    </form>
  )
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button variant="ghost" className="h-9 gap-2 px-1.5">
          <Avatar className="size-7"><AvatarFallback className="bg-primary/10 text-[11px] font-semibold text-primary">{initials(agent)}</AvatarFallback></Avatar>
          <span className="hidden max-w-28 truncate text-sm sm:inline">{agent}</span>
          <ChevronsUpDown className="size-3.5 text-muted-foreground" />
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end" className="w-56">
        <DropdownMenuLabel className="font-normal"><div className="text-sm font-medium">{agent}</div><div className="text-xs text-muted-foreground">Desk agent</div></DropdownMenuLabel>
        <DropdownMenuSeparator />
        <DropdownMenuItem onSelect={() => setEditing(true)}>Change display name</DropdownMenuItem>
        <DropdownMenuSub>
          <DropdownMenuSubTrigger>Theme</DropdownMenuSubTrigger>
          <DropdownMenuSubContent>
            <DropdownMenuRadioGroup value={theme} onValueChange={setTheme}>
              <DropdownMenuRadioItem value="light"><Sun />Light</DropdownMenuRadioItem>
              <DropdownMenuRadioItem value="dark"><Moon />Dark</DropdownMenuRadioItem>
              <DropdownMenuRadioItem value="system"><Laptop />System</DropdownMenuRadioItem>
            </DropdownMenuRadioGroup>
          </DropdownMenuSubContent>
        </DropdownMenuSub>
        {session?.auth_required && <>
          <DropdownMenuSeparator />
          <DropdownMenuItem variant="destructive" onSelect={() => { localStorage.removeItem(TOKEN_KEY); window.location.reload() }}><LogOut />Sign out</DropdownMenuItem>
        </>}
      </DropdownMenuContent>
    </DropdownMenu>
  )
}

function ThemeToggle() {
  const { resolvedTheme, setTheme } = useTheme()
  const dark = resolvedTheme === 'dark'
  return (
    <Button variant="ghost" size="icon" aria-label="Toggle dark mode" onClick={() => setTheme(dark ? 'light' : 'dark')}>
      {dark ? <Sun /> : <Moon />}
    </Button>
  )
}

/** ⌘K: jump to a page or an AWB. */
function CommandMenu({ open, setOpen }: { open: boolean; setOpen: (v: boolean) => void }) {
  const nav = useNavigate()
  const [q, setQ] = useState('')
  const { data } = useQuery({
    queryKey: ['convs', 'cmdk', q], enabled: open,
    queryFn: () => api<{ items: ConvSummary[] }>(`/api/ops/conversations?limit=8${q.trim() ? `&q=${encodeURIComponent(q.trim())}` : ''}`),
  })
  const go = (to: string) => { setOpen(false); setQ(''); nav(to) }
  return (
    <CommandDialog open={open} onOpenChange={setOpen} title="Jump to" description="Search pages and shipments">
      <CommandInput placeholder="Search AWB or page…" value={q} onValueChange={setQ} />
      <CommandList>
        <CommandEmpty>No matches.</CommandEmpty>
        <CommandGroup heading="Shipments">
          {(data?.items || []).map(c => (
            <CommandItem key={c.id} value={`${c.awb} ${c.customer} ${c.brand}`} onSelect={() => go(`/c/${c.id}`)}>
              <Channel channel={c.channel} voice={c.voice_call?.status} className="size-5" />
              <span className="font-mono text-xs">{c.awb}</span>
              <span className="truncate text-muted-foreground">{c.customer} · {c.brand}</span>
              <span className="ml-auto"><StatusBadge status={c.status} mode={c.mode} /></span>
            </CommandItem>
          ))}
        </CommandGroup>
        <CommandGroup heading="Pages">
          {NAV.map(({ to, label, icon: Icon }) => <CommandItem key={to} value={label} onSelect={() => go(to)}><Icon />{label}</CommandItem>)}
        </CommandGroup>
      </CommandList>
    </CommandDialog>
  )
}

function QuietBar({ q }: { q?: Session['quiet_hours'] }) {
  if (!q?.active) return null
  return (
    <div className="flex items-center justify-center gap-2 border-b bg-warning/10 px-4 py-1.5 text-center text-xs">
      <Moon className="size-3.5 text-warning-foreground" />
      <span>Quiet hours ({String(q.start_hour).padStart(2, '0')}:00 to {String(q.end_hour).padStart(2, '0')}:00 IST): new chats, reminders and calls are paused
        {q.resumes_at && ` until ${new Date(q.resumes_at).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}`}. Customer replies are still answered.</span>
    </div>
  )
}

function Console({ session }: { session?: Session }) {
  useOpsStream()
  const human = useNeedsHuman()
  const [cmd, setCmd] = useState(false)
  const [mobile, setMobile] = useState(false)
  useEffect(() => {
    const on = (e: KeyboardEvent) => { if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') { e.preventDefault(); setCmd(v => !v) } }
    window.addEventListener('keydown', on)
    return () => window.removeEventListener('keydown', on)
  }, [])
  return (
    <div className="flex min-h-screen bg-background">
      <aside className="sticky top-0 hidden h-screen w-60 shrink-0 border-r bg-sidebar lg:block">
        <SidebarBody session={session} human={human} />
      </aside>
      <Sheet open={mobile} onOpenChange={setMobile}>
        <SheetContent side="left" className="w-64 bg-sidebar p-0">
          <SheetTitle className="sr-only">Navigation</SheetTitle>
          <SidebarBody session={session} human={human} onNavigate={() => setMobile(false)} />
        </SheetContent>
      </Sheet>
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="sticky top-0 z-20 border-b bg-background/80 backdrop-blur-xl">
          <div className="flex h-14 items-center gap-2 px-4 lg:px-6">
            <Button variant="ghost" size="icon" className="lg:hidden" aria-label="Open navigation" onClick={() => setMobile(true)}><Menu /></Button>
            <button onClick={() => setCmd(true)}
              className="flex h-9 w-full max-w-sm items-center gap-2 rounded-lg border bg-muted/40 px-3 text-sm text-muted-foreground transition-colors hover:bg-muted">
              <Search className="size-4" /><span className="flex-1 text-left">Search AWB, pages…</span>
              <kbd className="hidden rounded border bg-background px-1.5 font-mono text-[10px] sm:inline">Ctrl K</kbd>
            </button>
            <div className="ml-auto flex items-center gap-1">
              <ThemeToggle />
              <Separator orientation="vertical" className="mx-1 h-5" />
              <UserMenu session={session} />
            </div>
          </div>
          <QuietBar q={session?.quiet_hours} />
        </header>
        <main className="mx-auto w-full max-w-[1440px] flex-1 px-4 py-6 lg:px-6">
          <Routes>
            <Route path="/" element={<Queue session={session} />} />
            <Route path="/c/:id" element={<Conversation />} />
            <Route path="/metrics" element={<Metrics />} />
            <Route path="/brands" element={<Brands />} />
            <Route path="/router" element={<RouterPanel />} />
            <Route path="/eval" element={<Eval />} />
          </Routes>
        </main>
      </div>
      <CommandMenu open={cmd} setOpen={setCmd} />
    </div>
  )
}

export function Shortcut({ children }: { children: ReactNode }) { return <CommandShortcut>{children}</CommandShortcut> }

export default function App() {
  const loc = useLocation()
  if (loc.pathname.startsWith('/chat/')) {
    return <Routes><Route path="/chat/:token" element={<CustomerChat />} /></Routes>
  }
  return <Shell />
}

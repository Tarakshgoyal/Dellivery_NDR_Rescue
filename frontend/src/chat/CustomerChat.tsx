import { useCallback, useEffect, useRef, useState } from 'react'
import { useParams } from 'react-router-dom'
import { AnimatePresence, motion } from 'motion/react'
import { BadgeCheck, CheckCheck, Lock, Mic, Phone, PhoneOff, SendHorizontal, Send, Volume2, X } from 'lucide-react'
import { API, api } from '@/api'
import { cn } from '@/lib/utils'

type ChatMsg = { id: number | string; sender: string; direction: string; text: string; at: string }
type Chat = {
  conversation_id: string; brand: string; item: string; lang: string; status: string; awb_tail: string
  messages: ChatMsg[]; voice_call: { status?: string }; telegram_url?: string | null
  voice: { prompt: string; options: string[]; confirm: string[]; speech_lang: string }
}

const T: Record<string, Record<string, string>> = {
  placeholder: { en: 'Type a message', hinglish: 'Message likhiye', hi: 'संदेश लिखें', ta: 'செய்தியை உள்ளிடவும்' },
  privacy: {
    en: 'Messages are only used to arrange your delivery. Reply STOP to opt out.',
    hinglish: 'Messages sirf aapki delivery ke liye hain. Band karne ke liye STOP likhiye.',
    hi: 'संदेश केवल आपकी डिलीवरी के लिए हैं। बंद करने के लिए STOP लिखें।',
    ta: 'செய்திகள் உங்கள் டெலிவரிக்காக மட்டுமே. நிறுத்த STOP என்று அனுப்புங்கள்.',
  },
  telegram: { en: 'Prefer Telegram? Continue this chat there', hinglish: 'Telegram pasand hai? Chat wahan jaari rakhiye', hi: 'टेलीग्राम पसंद है? चैट वहाँ जारी रखें', ta: 'டெலிகிராம் வேண்டுமா? அங்கே தொடருங்கள்' },
  optedOut: { en: "You've opted out. You won't receive more messages about this order.", hinglish: 'Aapne opt out kar diya hai. Is order ke baare mein aur message nahi aayenge.', hi: 'आपने ऑप्ट आउट कर दिया है। इस ऑर्डर के बारे में और संदेश नहीं आएँगे।', ta: 'நீங்கள் விலகிவிட்டீர்கள். இந்த ஆர்டர் பற்றி மேலும் செய்திகள் வராது.' },
  typing: { en: 'typing…', hinglish: 'typing…', hi: 'लिख रहे हैं…', ta: 'தட்டச்சு செய்கிறது…' },
  today: { en: 'Today', hinglish: 'Aaj', hi: 'आज', ta: 'இன்று' },
}
const t = (k: string, lang: string) => T[k][lang] || T[k].en

export default function CustomerChat() {
  const { token } = useParams()
  const [chat, setChat] = useState<Chat | null>(null)
  const [err, setErr] = useState('')
  const [text, setText] = useState('')
  const [typing, setTyping] = useState(false)
  const [hideTg, setHideTg] = useState(false)
  const endRef = useRef<HTMLDivElement>(null)

  const load = useCallback(async () => {
    try { setChat(await api<Chat>(`/api/chat/${token}`)) } catch (e) { setErr((e as Error).message) }
  }, [token])

  useEffect(() => {
    load()
    const es = new EventSource(`${API}/api/chat/${token}/stream`)
    let tm: number | undefined
    es.addEventListener('update', () => { clearTimeout(tm); tm = window.setTimeout(load, 250) })
    return () => { es.close(); clearTimeout(tm) }
  }, [token, load])
  useEffect(() => { endRef.current?.scrollIntoView({ behavior: 'smooth', block: 'end' }) }, [chat?.messages.length, typing])

  const send = async (msg: string) => {
    if (!msg.trim() || !chat) return
    setText('')
    setChat({ ...chat, messages: [...chat.messages, { id: `tmp${Date.now()}`, sender: 'customer', direction: 'in', text: msg, at: new Date().toISOString() }] })
    setTyping(true)
    try { await api(`/api/chat/${token}/messages`, { method: 'POST', json: { text: msg } }) } catch (e) { setErr((e as Error).message) }
    setTyping(false)
    load()
  }

  if (err && !chat) return <div className="grid h-screen place-items-center bg-wa-bg text-sm text-[#54656f]">Chat not found.</div>
  if (!chat) return <div className="grid h-screen place-items-center bg-wa-bg"><div className="size-6 animate-spin rounded-full border-2 border-wa-accent border-t-transparent" /></div>
  const ringing = chat.voice_call?.status === 'ringing' || chat.voice_call?.status === 'in_call'
  const lang = chat.lang
  const confirming = chat.status === 'confirming' && !typing

  return (
    <div className="flex h-[100dvh] justify-center bg-[#d1d7db]">
      <div className="relative flex w-full max-w-md flex-col bg-wa-bg shadow-2xl">
        <header className="flex items-center gap-3 bg-wa-header px-4 py-2.5 text-white">
          <div className="grid size-10 place-items-center rounded-full bg-white/20 text-lg font-semibold">{chat.brand[0]}</div>
          <div className="min-w-0 flex-1">
            <div className="flex items-center gap-1 font-semibold leading-tight">{chat.brand} Delivery <BadgeCheck className="size-4 fill-white/90 text-wa-header" /></div>
            <div className="truncate text-xs text-white/80">{typing ? t('typing', lang) : `Order ••${chat.awb_tail} · ${chat.item}`}</div>
          </div>
        </header>

        <AnimatePresence>
          {chat.telegram_url && !hideTg && chat.status !== 'opted_out' && (
            <motion.div initial={{ height: 0, opacity: 0 }} animate={{ height: 'auto', opacity: 1 }} exit={{ height: 0, opacity: 0 }} className="overflow-hidden">
              <div className="flex items-center gap-2 border-b border-black/5 bg-white/95 px-3 py-2 text-[13px]">
                <span className="grid size-7 place-items-center rounded-full bg-telegram text-white"><Send className="size-3.5" /></span>
                <a href={chat.telegram_url} target="_blank" rel="noreferrer" className="flex-1 font-medium text-[#0b6aa2] hover:underline">{t('telegram', lang)}</a>
                <button onClick={() => setHideTg(true)} aria-label="Dismiss" className="rounded-full p-1 text-[#667781] hover:bg-black/5"><X className="size-4" /></button>
              </div>
            </motion.div>)}
        </AnimatePresence>

        <div className="flex-1 space-y-1.5 overflow-y-auto px-3 py-3 scrollbar-thin"
          style={{ backgroundImage: 'radial-gradient(rgba(0,0,0,0.045) 1px, transparent 1px)', backgroundSize: '16px 16px' }}>
          <div className="mx-auto mb-1 w-fit rounded-lg bg-white/90 px-2.5 py-0.5 text-[11px] font-medium text-[#54656f] shadow-sm">{t('today', lang)}</div>
          <div className="mx-auto mb-2 flex w-fit max-w-[90%] items-start gap-1.5 rounded-lg bg-[#ffeecd] px-3 py-1.5 text-center text-[11.5px] leading-snug text-[#54656f] shadow-sm">
            <Lock className="mt-0.5 size-3 shrink-0" />{t('privacy', lang)}
          </div>
          <AnimatePresence initial={false}>
            {chat.messages.map(m => {
              const mine = m.direction === 'in'
              return (
                <motion.div key={m.id} initial={{ opacity: 0, y: 8, scale: 0.97 }} animate={{ opacity: 1, y: 0, scale: 1 }} transition={{ duration: 0.18 }}
                  className={cn('flex', mine ? 'justify-end' : 'justify-start')}>
                  <div className={cn('relative max-w-[82%] rounded-lg px-2.5 pb-1 pt-1.5 text-[14.5px] leading-snug text-[#111b21] shadow-[0_1px_0.5px_rgba(11,20,26,0.13)]',
                    mine ? 'rounded-tr-none bg-wa-out' : 'rounded-tl-none bg-white')}>
                    <span className="whitespace-pre-wrap break-words">{m.text}</span>
                    <span className="float-right ml-2 mt-1.5 flex items-center gap-0.5 text-[10.5px] text-[#667781]">
                      {new Date(m.at).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}
                      {mine && <CheckCheck className="size-3.5 text-[#53bdeb]" />}
                    </span>
                  </div>
                </motion.div>)
            })}
          </AnimatePresence>
          {typing && (
            <div className="flex">
              <div className="flex gap-1 rounded-lg rounded-tl-none bg-white px-3 py-3 shadow-sm">
                {[0, 1, 2].map(i => <motion.span key={i} className="size-1.5 rounded-full bg-[#8696a0]" animate={{ y: [0, -3, 0] }} transition={{ duration: 0.9, repeat: Infinity, delay: i * 0.15 }} />)}
              </div>
            </div>)}
          <div ref={endRef} />
        </div>

        {chat.status === 'opted_out' ? <div className="bg-[#f0f2f5] p-3 text-center text-xs text-[#667781]">{t('optedOut', lang)}</div> : (
          <div className="bg-[#f0f2f5]">
            <AnimatePresence>
              {confirming && (
                <motion.div initial={{ opacity: 0, y: 6 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0, y: 6 }} className="flex gap-2 px-2 pt-2">
                  {chat.voice.confirm.map(o => (
                    <button key={o} onClick={() => send(o)} className="flex-1 rounded-full border border-wa-accent/40 bg-white px-3 py-1.5 text-sm font-medium text-[#008069] shadow-sm transition-colors hover:bg-[#e7f8f2]">{o}</button>))}
                </motion.div>)}
            </AnimatePresence>
            <form className="flex items-center gap-2 p-2" onSubmit={e => { e.preventDefault(); send(text) }}>
              <input className="h-10 flex-1 rounded-full bg-white px-4 text-[15px] text-[#111b21] outline-none placeholder:text-[#8696a0]" placeholder={t('placeholder', lang)} value={text} onChange={e => setText(e.target.value)} />
              <button className="grid size-10 place-items-center rounded-full bg-wa-accent text-white shadow-sm transition-transform active:scale-95 disabled:opacity-60" aria-label="Send" disabled={!text.trim()}><SendHorizontal className="size-5" /></button>
            </form>
          </div>)}
        {ringing && <VoiceCall token={token!} chat={chat} onChange={load} />}
      </div>
    </div>
  )
}

type SR = { lang: string; interimResults: boolean; maxAlternatives: number; start: () => void; stop: () => void; onresult: ((e: any) => void) | null; onend: (() => void) | null; onerror: (() => void) | null }

function VoiceCall({ token, chat, onChange }: { token: string; chat: Chat; onChange: () => void }) {
  const [live, setLive] = useState(chat.voice_call.status === 'in_call')
  const [heard, setHeard] = useState('')
  const [botSaid, setBotSaid] = useState('')
  const [listening, setListening] = useState(false)
  const recRef = useRef<SR | null>(null)
  const lang = chat.voice.speech_lang

  const speak = (s: string) => {
    setBotSaid(s)
    if (!('speechSynthesis' in window)) return
    window.speechSynthesis.cancel()
    const u = new SpeechSynthesisUtterance(s)
    u.lang = lang
    const v = window.speechSynthesis.getVoices().find(v => v.lang === lang)
    if (v) u.voice = v
    window.speechSynthesis.speak(u)
  }
  const voice = (action: string, text?: string) => api(`/api/chat/${token}/voice`, { method: 'POST', json: { action, text } })

  const say = async (s: string) => {
    setHeard(s)
    const r = await voice('say', s)
    const reply = (r.messages || []).map((m: { text: string }) => m.text).join(' ')
    if (reply) speak(reply)
    onChange()
    if (r.status === 'completed') setTimeout(() => { window.speechSynthesis?.cancel(); onChange() }, 6000)
  }
  const listen = () => {
    const Ctor = (window as any).SpeechRecognition || (window as any).webkitSpeechRecognition
    if (!Ctor) { setHeard('Speech recognition is not available in this browser. Tap an option instead.'); return }
    const rec: SR = new Ctor()
    rec.lang = lang; rec.interimResults = false; rec.maxAlternatives = 1
    rec.onresult = (e: any) => say(e.results[0][0].transcript)
    rec.onend = () => setListening(false)
    rec.onerror = () => setListening(false)
    recRef.current = rec
    setListening(true)
    rec.start()
  }
  useEffect(() => () => { recRef.current?.stop(); window.speechSynthesis?.cancel() }, [])

  return (
    <motion.div initial={{ opacity: 0 }} animate={{ opacity: 1 }}
      className="absolute inset-0 z-50 flex flex-col items-center justify-between bg-gradient-to-b from-[#0b3d36] via-[#082c27] to-[#06201c] p-6 text-white">
      <div className="mt-10 text-center">
        <div className="relative mx-auto mb-5 grid size-24 place-items-center">
          {!live && [0, 1].map(i => <motion.span key={i} className="absolute inset-0 rounded-full border border-white/30" animate={{ scale: [1, 1.6], opacity: [0.6, 0] }} transition={{ duration: 1.8, repeat: Infinity, delay: i * 0.9 }} />)}
          <div className="grid size-24 place-items-center rounded-full bg-white/15 text-3xl font-semibold">{chat.brand[0]}</div>
        </div>
        <div className="text-xl font-semibold">{chat.brand} Delivery</div>
        <div className="mt-1 text-sm text-white/70">{live ? (listening ? 'Listening…' : 'On call') : 'Incoming voice call…'}</div>
      </div>
      {live && (
        <div className="w-full space-y-3">
          {botSaid && <div className="flex gap-2 rounded-2xl bg-white/10 p-3 text-sm"><Volume2 className="mt-0.5 size-4 shrink-0" />{botSaid}</div>}
          {heard && <div className="ml-auto flex w-fit max-w-[90%] gap-2 rounded-2xl bg-wa-accent/30 p-3 text-sm"><Mic className="mt-0.5 size-4 shrink-0" />{heard}</div>}
          <div className="grid grid-cols-1 gap-2">
            {(chat.status === 'confirming' ? chat.voice.confirm : chat.voice.options).map((o, i) => (
              <button key={o} className="rounded-xl bg-white/10 px-3 py-2.5 text-left text-sm transition-colors hover:bg-white/20" onClick={() => say(o)}><span className="mr-2 text-white/50">{i + 1}</span>{o}</button>))}
          </div>
          <button className="flex w-full items-center justify-center gap-2 rounded-xl bg-white/20 py-2.5 text-sm font-medium" onClick={listen} disabled={listening}><Mic className="size-4" />{listening ? 'Listening…' : 'Speak your answer'}</button>
        </div>)}
      <div className="mb-6 flex gap-12">
        {!live ? <>
          <button className="grid size-16 place-items-center rounded-full bg-[#e53935] shadow-lg" aria-label="Decline" onClick={async () => { await voice('decline'); onChange() }}><PhoneOff className="size-7" /></button>
          <button className="grid size-16 place-items-center rounded-full bg-wa-accent shadow-lg" aria-label="Answer" onClick={async () => { await voice('answer'); setLive(true); speak(chat.voice.prompt); onChange() }}><Phone className="size-7" /></button>
        </> : <button className="grid size-16 place-items-center rounded-full bg-[#e53935] shadow-lg" aria-label="Hang up" onClick={async () => { window.speechSynthesis?.cancel(); await voice('hangup'); onChange() }}><PhoneOff className="size-7" /></button>}
      </div>
    </motion.div>
  )
}

/**
 * Small motion pieces in the spirit of React Bits (reactbits.dev): count-up numbers, a cursor
 * spotlight card, shiny text, an aurora background, and a fade-up wrapper. Written for this app,
 * with prefers-reduced-motion respected everywhere.
 */
import { animate, motion, useInView, useMotionValue, useReducedMotion, useTransform } from 'motion/react'
import { useEffect, useRef, type ComponentProps, type MouseEvent, type ReactNode } from 'react'
import { cn } from '@/lib/utils'

/** Animated number. Re-animates from the previous value when `value` changes (live metrics). */
export function CountUp({ value, decimals = 0, prefix = '', suffix = '', duration = 0.9, className }:
  { value: number; decimals?: number; prefix?: string; suffix?: string; duration?: number; className?: string }) {
  const ref = useRef<HTMLSpanElement>(null)
  const inView = useInView(ref, { once: true })
  const reduce = useReducedMotion()
  const mv = useMotionValue(0)
  const text = useTransform(mv, v => `${prefix}${v.toLocaleString('en-IN', { minimumFractionDigits: decimals, maximumFractionDigits: decimals })}${suffix}`)
  useEffect(() => {
    if (!inView) return
    if (reduce) { mv.set(value); return }
    const c = animate(mv, value, { duration, ease: [0.16, 1, 0.3, 1] })
    return () => c.stop()
  }, [value, inView, reduce, duration, mv])
  return <motion.span ref={ref} className={cn('tabular', className)}>{text}</motion.span>
}

/** Card with a soft radial highlight that follows the cursor. */
export function SpotlightCard({ className, children, color = 'color-mix(in oklch, var(--primary) 12%, transparent)', ...rest }:
  ComponentProps<'div'> & { color?: string }) {
  const ref = useRef<HTMLDivElement>(null)
  const onMove = (e: MouseEvent<HTMLDivElement>) => {
    const el = ref.current
    if (!el) return
    const r = el.getBoundingClientRect()
    el.style.setProperty('--mx', `${e.clientX - r.left}px`)
    el.style.setProperty('--my', `${e.clientY - r.top}px`)
  }
  return (
    <div ref={ref} onMouseMove={onMove}
      className={cn('group/spot relative overflow-hidden rounded-xl border bg-card text-card-foreground shadow-xs', className)} {...rest}>
      <div aria-hidden className="pointer-events-none absolute inset-0 opacity-0 transition-opacity duration-300 group-hover/spot:opacity-100"
        style={{ background: `radial-gradient(420px circle at var(--mx, 50%) var(--my, 50%), ${color}, transparent 45%)` }} />
      <div className="relative">{children}</div>
    </div>
  )
}

/** Text with a slow light sweep. */
export function ShinyText({ children, className }: { children: ReactNode; className?: string }) {
  return (
    <span className={cn('animate-shine bg-[length:200%_auto] bg-clip-text text-transparent motion-reduce:animate-none', className)}
      style={{ backgroundImage: 'linear-gradient(110deg, var(--foreground) 35%, color-mix(in oklch, var(--primary) 70%, white) 50%, var(--foreground) 65%)' }}>
      {children}
    </span>
  )
}

/** Blurred drifting colour fields, for the sign-in page. */
export function Aurora({ className }: { className?: string }) {
  return (
    <div aria-hidden className={cn('pointer-events-none absolute inset-0 overflow-hidden', className)}>
      <div className="absolute -left-1/4 -top-1/3 h-[70vh] w-[70vh] animate-aurora rounded-full bg-[oklch(0.62_0.2_258)] opacity-40 blur-[110px] motion-reduce:animate-none" />
      <div className="absolute -right-1/4 top-1/4 h-[60vh] w-[60vh] animate-aurora rounded-full bg-[oklch(0.7_0.16_200)] opacity-30 blur-[120px] [animation-delay:-6s] motion-reduce:animate-none" />
      <div className="absolute -bottom-1/3 left-1/3 h-[55vh] w-[55vh] animate-aurora rounded-full bg-[oklch(0.6_0.2_295)] opacity-30 blur-[120px] [animation-delay:-12s] motion-reduce:animate-none" />
      <div className="absolute inset-0 bg-[radial-gradient(color-mix(in_oklch,var(--foreground)_9%,transparent)_1px,transparent_1px)] [background-size:22px_22px] [mask-image:radial-gradient(ellipse_at_center,black_30%,transparent_75%)]" />
    </div>
  )
}

/** Fade + rise on mount; stagger children with `delay`. */
export function FadeUp({ children, delay = 0, className }: { children: ReactNode; delay?: number; className?: string }) {
  const reduce = useReducedMotion()
  return (
    <motion.div className={className} initial={reduce ? false : { opacity: 0, y: 8 }} animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.35, delay, ease: [0.16, 1, 0.3, 1] }}>
      {children}
    </motion.div>
  )
}

/** A live "on air" dot. */
export function PulseDot({ className }: { className?: string }) {
  return <span aria-hidden className={cn('inline-block size-2 rounded-full bg-current animate-pulse-ring motion-reduce:animate-none', className)} />
}

import { useEffect, useLayoutEffect, useRef } from 'react'
import { KindTile } from '../../patterns'
import { AGNES_ORB_LARGE } from '../../patterns/aura/avatarSvg'
import { McpIcon } from '../mcp-sources/McpIcon'
import { cardAttention, glyphOf, toneOf } from './columns'
import { displayName } from './display'
import { tabOfSection } from './state'
import { isChild, IN_STACK, type Entry, type ViewId } from './types'

const MAX_ITEMS = 7
const TURN_SECONDS = 90
const TILT = (-6 * Math.PI) / 180
const RINGS = [
  { rx: 32, ry: 13, speed: 1.35 },
  { rx: 46, ry: 19, speed: 1 },
] as const
const ASPECT = 2.2
const ORDER: ViewId[] = ['skills', 'data', 'connections', 'files', 'apps']

const PARTICLE_TONES = ['skill', 'data', 'app', 'agent', 'connection', 'memory'] as const

const FLOAT_SPOTS: readonly [number, number, number][] = [
  [9, 52, 0.55],
  [21, 22, 0.8],
  [25, 76, 1],
  [37, 46, 0.65],
  [47, 16, 0.9],
  [51, 74, 0.75],
  [61, 42, 1],
  [71, 18, 0.6],
  [75, 72, 0.85],
  [87, 40, 0.95],
  [92, 78, 0.6],
]

function AgnesOrb() {
  return (
    <img className="library-orbit__orb" src={AGNES_ORB_LARGE} alt="" aria-hidden decoding="async" />
  )
}

export interface OrbitItem {
  entry: Entry
  waiting: boolean
}

const usedBy = (entry: Entry) => entry.page.usage?.installed ?? 0

export function orbitItems(entries: readonly Entry[], max = MAX_ITEMS): OrbitItem[] {
  const top = entries.filter((e) => !isChild(e))
  const waiting = (e: Entry) => e.section.key === 'mcp_source' && cardAttention(e) !== ''
  const pools = ORDER.map((view) =>
    top
      .filter((e) => tabOfSection(e.section.key) === view)
      .filter(
        (e) =>
          view !== 'skills' ||
          (e.page.stack_state === IN_STACK && e.page.requirement !== 'required'),
      )
      .sort((a, b) => Number(waiting(b)) - Number(waiting(a)) || usedBy(b) - usedBy(a)),
  )
  const out: Entry[] = []
  for (let round = 0; out.length < max; round++) {
    const picked = pools.map((pool) => pool[round]).filter((e): e is Entry => Boolean(e))
    if (picked.length === 0) break
    out.push(...picked.slice(0, max - out.length))
  }
  const missing = top.filter((e) => waiting(e) && !out.includes(e))
  for (const entry of missing) {
    let at = out.length - 1
    while (at >= 0 && waiting(out[at]!)) at--
    if (at < 0) break
    out[at] = entry
  }
  return out.map((entry) => ({ entry, waiting: waiting(entry) }))
}

function OrbitMark({ entry }: { entry: Entry }) {
  if (entry.section.key === 'mcp_source')
    return (
      <span className="library-orbit__logo">
        <McpIcon
          slug={entry.connection?.catalog_slug}
          name={entry.connection?.catalog_name || entry.name}
          size={24}
        />
      </span>
    )
  return <KindTile kind={glyphOf(entry)} tone={toneOf(entry)} size={44} />
}

interface Node {
  key: string
  ring: number
  angle: number
  z: string
}

interface Placement {
  ring: number
  angle: number
}

const TAU = Math.PI * 2
const FRAME_MS = 33

export const prefersReducedMotion = () =>
  typeof window !== 'undefined' &&
  typeof window.matchMedia === 'function' &&
  window.matchMedia('(prefers-reduced-motion: reduce)').matches

function widestGap(angles: number[]): number {
  if (angles.length === 0) return 0
  const sorted = angles.map((a) => ((a % TAU) + TAU) % TAU).sort((a, b) => a - b)
  let best = 0
  let at = sorted[0]! + Math.PI
  sorted.forEach((a, i) => {
    const next = i === sorted.length - 1 ? sorted[0]! + TAU : sorted[i + 1]!
    if (next - a > best) {
      best = next - a
      at = a + best / 2
    }
  })
  return at
}

export function placeKeys(
  keys: readonly string[],
  memory: ReadonlyMap<string, Placement>,
): Map<string, Placement> {
  const out = new Map<string, Placement>()
  for (const key of keys) {
    const known = memory.get(key)
    if (known) out.set(key, known)
  }
  for (const key of keys) {
    if (out.has(key)) continue
    const rings = [0, 1].map((ring) => [...out.values()].filter((p) => p.ring === ring))
    const ring = rings[0]!.length <= rings[1]!.length ? 0 : 1
    const taken = rings[ring]!.map((p) => p.angle)
    out.set(key, { ring, angle: taken.length ? widestGap(taken) : ring * 0.7 })
  }
  return out
}

export function LibraryOrbit({
  items,
  label,
  highlight = null,
  floating = false,
}: {
  items: readonly OrbitItem[]
  label: string
  highlight?: ViewId | null
  floating?: boolean
}) {
  const root = useRef<HTMLDivElement>(null)
  const placements = useRef(new Map<string, Placement>())
  const firstKeys = useRef<Set<string> | null>(null)
  const paused = useRef(false)
  const held = useRef(false)
  const kick = useRef<() => void>(() => {})
  useEffect(() => {
    held.current = Boolean(highlight)
    kick.current()
  }, [highlight])
  if (firstKeys.current === null) firstKeys.current = new Set(items.map((i) => i.entry.key))
  const signature = items.map((i) => `${i.entry.key}${i.waiting ? '!' : ''}`).join('|')

  useLayoutEffect(() => {
    const el = root.current
    if (!el) return
    const memory = placements.current
    const reduce = prefersReducedMotion()
    const tiles = new Map<string, HTMLElement>()
    el.querySelectorAll<HTMLElement>('[data-orbit-key]').forEach((t) => {
      tiles.set(t.dataset.orbitKey!, t)
    })
    const placed = placeKeys([...tiles.keys()], memory)
    const nodes: Node[] = [...placed].map(([key, p]) => ({ key, ...p, z: '' }))
    let width = el.clientWidth
    let height = el.clientHeight
    if (floating) {
      const keys = [...tiles.keys()]
      const spread = () =>
        keys.forEach((key, i) => {
          const [x, y, depth] = FLOAT_SPOTS[i % FLOAT_SPOTS.length]!
          const tile = tiles.get(key)!
          tile.style.transform = `translate(${((x / 100) * width).toFixed(1)}px, ${((y / 100) * height).toFixed(1)}px)`
          tile.style.setProperty('--depth-scale', (0.78 + depth * 0.3).toFixed(3))
          tile.style.setProperty('--depth-opacity', (0.55 + depth * 0.45).toFixed(2))
          tile.style.setProperty('--orbit-z', String(Math.round(depth * 10)))
          tile.style.setProperty('--float-duration', `${6 + (i % 4) * 1.3}s`)
          tile.style.setProperty('--float-delay', `${-i * 0.7}s`)
        })
      spread()
      const watch =
        typeof ResizeObserver === 'undefined'
          ? null
          : new ResizeObserver(() => {
              width = el.clientWidth
              height = el.clientHeight
              spread()
            })
      watch?.observe(el)
      return () => watch?.disconnect()
    }
    const place = (dt: number) => {
      for (const node of nodes) {
        const ring = RINGS[node.ring]!
        if (dt > 0) node.angle += dt * (TAU / TURN_SECONDS) * ring.speed
        const x0 = Math.cos(node.angle) * ring.rx
        const y0 = Math.sin(node.angle) * ring.ry
        const x = 50 + x0 * Math.cos(TILT) - y0 * Math.sin(TILT)
        const y = 50 + (x0 * Math.sin(TILT) + y0 * Math.cos(TILT)) * ASPECT
        const depth = (Math.sin(node.angle) + 1) / 2
        const tile = tiles.get(node.key)!
        tile.style.transform = `translate(${((x / 100) * width).toFixed(1)}px, ${((y / 100) * height).toFixed(1)}px)`
        tile.style.setProperty('--depth-scale', (0.78 + depth * 0.3).toFixed(3))
        tile.style.setProperty('--depth-opacity', (0.5 + depth * 0.5).toFixed(2))
        const z = String(depth > 0.5 ? 10 + Math.round(depth * 10) : 2)
        if (z !== node.z) {
          node.z = z
          tile.style.setProperty('--orbit-z', z)
        }
      }
    }
    place(0)
    let raf = 0
    let last = 0
    let visible = true
    const running = () => !reduce && visible && !document.hidden && !paused.current && !held.current
    const loop = (t: number) => {
      raf = 0
      if (!running()) return
      if (last && t - last < FRAME_MS) {
        raf = requestAnimationFrame(loop)
        return
      }
      const dt = last ? Math.min(0.1, (t - last) / 1000) : 0
      last = t
      place(dt)
      raf = requestAnimationFrame(loop)
    }
    const resume = () => {
      if (raf || !running()) return
      last = 0
      raf = requestAnimationFrame(loop)
    }
    kick.current = resume
    const io =
      typeof IntersectionObserver === 'undefined'
        ? null
        : new IntersectionObserver(([entry]) => {
            visible = entry?.isIntersecting ?? true
            resume()
          })
    io?.observe(el)
    const ro =
      typeof ResizeObserver === 'undefined'
        ? null
        : new ResizeObserver(() => {
            width = el.clientWidth
            height = el.clientHeight
            place(0)
          })
    ro?.observe(el)
    document.addEventListener('visibilitychange', resume)
    resume()
    return () => {
      cancelAnimationFrame(raf)
      kick.current = () => {}
      io?.disconnect()
      ro?.disconnect()
      document.removeEventListener('visibilitychange', resume)
      for (const node of nodes) memory.set(node.key, { ring: node.ring, angle: node.angle })
    }
  }, [signature, floating])

  return (
    <div
      ref={root}
      className={[
        'library-orbit',
        highlight && 'library-orbit--focus',
        floating && 'library-orbit--float',
      ]
        .filter(Boolean)
        .join(' ')}
      role="img"
      aria-label={label}
      onPointerOver={(event) => {
        paused.current = Boolean((event.target as HTMLElement).closest('.library-orbit__tile'))
        kick.current()
      }}
      onPointerLeave={() => {
        paused.current = false
        kick.current()
      }}
    >
      {!floating && (
        <>
          <svg
            className="library-orbit__rings"
            viewBox="0 0 100 45.45"
            preserveAspectRatio="none"
            aria-hidden
          >
            {RINGS.map((ring) => (
              <ellipse
                key={ring.rx}
                cx="50"
                cy="22.73"
                rx={ring.rx}
                ry={ring.ry}
                transform="rotate(-6 50 22.73)"
              />
            ))}
          </svg>
          <span className="library-orbit__halo" aria-hidden />
          <AgnesOrb />
        </>
      )}
      {!floating &&
        PARTICLE_TONES.map((tone, i) => (
          <span
            key={`particle-${tone}`}
            data-orbit-key={`~particle-${i}`}
            className="library-orbit__tile library-orbit__particle"
            style={{ ['--particle-color' as string]: `var(--ds-kind-${tone})` }}
            aria-hidden
          />
        ))}
      {items.map(({ entry, waiting }) => (
        <span
          key={entry.key}
          data-orbit-key={entry.key}
          className={[
            'library-orbit__tile',
            waiting ? 'library-orbit__tile--waiting' : '',
            firstKeys.current!.has(entry.key) ? '' : 'library-orbit__tile--arrive',
            highlight && tabOfSection(entry.section.key) === highlight
              ? 'library-orbit__tile--lit'
              : '',
          ]
            .filter(Boolean)
            .join(' ')}
          aria-hidden
        >
          <span className="library-orbit__body">
            <span className="library-orbit__mark">
              <OrbitMark entry={entry} />
            </span>
          </span>
          <span className="library-orbit__tip">
            {displayName(entry)}
            {waiting ? ' · Sign in needed' : ''}
          </span>
        </span>
      ))}
    </div>
  )
}

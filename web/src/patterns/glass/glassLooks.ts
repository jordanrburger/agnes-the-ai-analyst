import { agentColorFor } from '../identityColors'
import { createApiClient } from '../../api/client'
import { afterFrame } from '../../afterFrame'

export const GLASS_COLORS = [
  'cobalt',
  'violet',
  'magenta',
  'rose',
  'amber',
  'lime',
  'emerald',
  'teal',
  'pearl',
  'midnight',
] as const
export type GlassColour = (typeof GLASS_COLORS)[number]

export const GLASS_SHAPES = ['pebble', 'loaf', 'bean', 'egg', 'cloud', 'dome'] as const
export type GlassShape = (typeof GLASS_SHAPES)[number]

export const GLASS_SHAPE_LABEL: Record<GlassShape, string> = {
  pebble: 'Pebble',
  loaf: 'Loaf',
  bean: 'Bean',
  egg: 'Egg',
  cloud: 'Cloud',
  dome: 'Dome',
}

export function glassShapeFor(seed: string): GlassShape {
  let h = 2166136261
  for (let i = 0; i < seed.length; i++) h = Math.imul(h ^ seed.charCodeAt(i), 16777619)
  return GLASS_SHAPES[(h >>> 0) % GLASS_SHAPES.length] ?? 'pebble'
}

export const GLASS_ACCESSORIES = [
  'glasses',
  'monocle',
  'flower',
  'headset',
  'antenna',
  'visor',
  'cap',
  'bowtie',
  'pencil',
  'sprout',
] as const
export type GlassAccessory = (typeof GLASS_ACCESSORIES)[number] | 'none'

export interface GlassLook {
  colour: GlassColour
  accessory: GlassAccessory
  shape: GlassShape
}

export interface LookHint {
  colour?: string | null
  accessory?: string | null
  shape?: string | null
}

export const GLASS_ROLE: Record<Exclude<GlassAccessory, 'none'>, string> = {
  glasses: 'Analyst',
  monocle: 'Finance',
  flower: 'Marketing',
  headset: 'Support',
  antenna: 'Monitoring',
  visor: 'Engineering',
  cap: 'Research',
  bowtie: 'Sales',
  pencil: 'Writer',
  sprout: 'Generalist',
}

export const GLASS_TONE: Record<GlassColour, { main: string; light: string; label: string }> = {
  cobalt: { main: '#1a3fe6', light: '#5c9bfa', label: 'Cobalt' },
  violet: { main: '#7032d9', light: '#b97ef2', label: 'Violet' },
  magenta: { main: '#d02eb4', light: '#f67ad5', label: 'Magenta' },
  rose: { main: '#e61a53', light: '#fb6577', label: 'Blush' },
  amber: { main: '#f4541c', light: '#ffbb3d', label: 'Amber' },
  lime: { main: '#4fb81f', light: '#b6e85a', label: 'Lime' },
  emerald: { main: '#0f9c6b', light: '#3ed98a', label: 'Emerald' },
  teal: { main: '#1088b8', light: '#36d6e6', label: 'Teal' },
  pearl: { main: '#acacbd', light: '#eaeaf0', label: 'Pearl' },
  midnight: { main: '#3a30c4', light: '#7c86f6', label: 'Midnight' },
}

const FROM_LEGACY: Record<string, GlassColour> = {
  lime: 'lime',
  green: 'emerald',
  teal: 'teal',
  sky: 'cobalt',
  slate: 'midnight',
  violet: 'violet',
  orchid: 'magenta',
  pink: 'rose',
  peach: 'pearl',
  amber: 'amber',
}

export const glassColourFor = (seed: string): GlassColour =>
  FROM_LEGACY[agentColorFor(seed).name] ?? 'cobalt'

const isColour = (v: unknown): v is GlassColour => GLASS_COLORS.includes(v as GlassColour)
const isAccessory = (v: unknown): v is GlassAccessory =>
  v === 'none' || GLASS_ACCESSORIES.includes(v as Exclude<GlassAccessory, 'none'>)
const isShape = (v: unknown): v is GlassShape => GLASS_SHAPES.includes(v as GlassShape)

function parseLook(id: string, raw: unknown): GlassLook | null {
  const [colour, accessory, shape] = Array.isArray(raw) ? raw : []
  if (!isColour(colour) || !isAccessory(accessory)) return null
  return { colour, accessory, shape: isShape(shape) ? shape : glassShapeFor(id) }
}

interface Store {
  on: boolean
  edit: boolean
  looks: Map<string, GlassLook>
  picked: Map<string, GlassLook>
}

let store: Store | null = null
let version = 0
const listeners = new Set<() => void>()

function readBootstrap(): Store {
  const looks = new Map<string, GlassLook>()
  const picked = new Map<string, GlassLook>()
  const off = { on: false, edit: false, looks, picked }
  if (typeof document === 'undefined') return off
  const node = document.getElementById('agent-avatar-looks')
  if (!node?.textContent) return off
  try {
    const parsed = JSON.parse(node.textContent) as {
      looks?: Record<string, unknown>
      edit?: unknown
    }
    for (const [id, raw] of Object.entries(parsed.looks ?? {})) {
      const look = parseLook(id, raw)
      if (look) looks.set(id, look)
    }
    return { on: true, edit: parsed.edit !== false, looks, picked }
  } catch {
    return off
  }
}

let channel: BroadcastChannel | null = null

function lookChannel(): BroadcastChannel | null {
  if (channel || typeof BroadcastChannel === 'undefined') return channel
  channel = new BroadcastChannel('agnes-agent-looks')
  channel.onmessage = (event: MessageEvent) => {
    const { seed, look } = (event.data ?? {}) as { seed?: unknown; look?: unknown }
    if (typeof seed !== 'string') return
    const parsed = parseLook(seed, look)
    if (parsed) applyPick(seed, parsed)
  }
  return channel
}

function current(): Store {
  if (!store) {
    store = readBootstrap()
    if (store.on) lookChannel()
  }
  return store
}

export const glassEnabled = (): boolean => current().on

export const looksEditable = (): boolean => current().on && current().edit

export function lookFor(seed: string, override?: LookHint | null): GlassLook {
  const fresh = current().picked.get(seed)
  if (fresh) return fresh
  const known = current().looks.get(seed)
  const colour = isColour(override?.colour)
    ? override.colour
    : (known?.colour ?? glassColourFor(seed))
  const accessory = isAccessory(override?.accessory)
    ? override.accessory
    : (known?.accessory ?? 'none')
  const shape = isShape(override?.shape) ? override.shape : (known?.shape ?? glassShapeFor(seed))
  return { colour, accessory, shape }
}

function applyPick(seed: string, look: GlassLook): void {
  current().picked.set(seed, look)
  rememberLook(seed, look, true)
}

export function pickLook(seed: string, look: GlassLook): void {
  applyPick(seed, look)
  lookChannel()?.postMessage({ seed, look: [look.colour, look.accessory, look.shape] })
}

export function rememberLook(seed: string, look: GlassLook, force = false): void {
  const s = current()
  const known = s.looks.get(seed)
  if (
    !force &&
    known &&
    known.colour === look.colour &&
    known.accessory === look.accessory &&
    known.shape === look.shape
  )
    return
  s.looks.set(seed, look)
  version++
  listeners.forEach((l) => l())
  if (typeof document !== 'undefined')
    document.dispatchEvent(new CustomEvent('agnes:agent-looks', { detail: { seed } }))
}

export const hasLook = (seed: string): boolean => current().looks.has(seed)

let lastFetch = 0
let inFlight: Promise<void> | null = null

export function refreshLooks(force = false): Promise<void> {
  if (!current().on || !('fetch' in globalThis)) return Promise.resolve()
  const now = Date.now()
  if (inFlight) return force ? inFlight.then(() => refreshLooks(true)) : inFlight
  if (!force && now - lastFetch < 20000) return Promise.resolve()
  lastFetch = now
  inFlight = afterFrame(2)
    .then(() => createApiClient('').GET('/api/v1/agents/avatar-looks'))
    .then(({ data }) => {
      for (const [id, raw] of Object.entries(data?.looks ?? {})) {
        const look = parseLook(id, raw)
        if (look) rememberLook(id, look)
      }
    })
    .catch(() => undefined)
    .finally(() => {
      inFlight = null
    })
  return inFlight
}

export function subscribeLooks(listener: () => void): () => void {
  listeners.add(listener)
  return () => listeners.delete(listener)
}

export const looksVersion = () => version

export function resetLooksForTests(): void {
  channel?.close()
  channel = null
  store = null
  lastFetch = 0
  version++
}

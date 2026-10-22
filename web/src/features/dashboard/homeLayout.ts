import { useCallback, useEffect, useRef, useState } from 'react'
import type { ConnectionSource } from '../my-connections/api'
import type { LandingToggle } from '../../patterns'

export type HomeSection = 'numbers' | 'needs' | 'today' | 'tasks' | 'new' | 'pickup'

export interface HomeLayout {
  sections: Partial<Record<HomeSection, boolean>>
  today: Partial<Record<string, boolean>>
  order?: HomeSection[]
  widths?: Partial<Record<HomeSection, SectionWidth>>
}

export const DEFAULT_LAYOUT: HomeLayout = { sections: {}, today: {} }

export type SectionWidth = 'full' | 'half'

export const SECTION_WIDTH: Record<HomeSection, SectionWidth> = {
  numbers: 'full',
  needs: 'half',
  today: 'half',
  tasks: 'half',
  new: 'half',
  pickup: 'full',
}

export const HOME_SECTIONS: { key: HomeSection; label: string }[] = [
  { key: 'numbers', label: 'Your numbers' },
  { key: 'needs', label: 'Needs you' },
  { key: 'today', label: 'Today' },
  { key: 'tasks', label: 'Tasks' },
  { key: 'new', label: 'New for you' },
  { key: 'pickup', label: 'Recent artifacts' },
]

export const sectionLabel = (key: HomeSection) =>
  HOME_SECTIONS.find((section) => section.key === key)?.label ?? key

const TODAY_DEFAULTS: Record<string, boolean> = { runs: true, meeting: true }

const COMING: Record<string, string> = {
  slack: 'Messages',
  gmail: 'Email',
  github: 'Pull requests',
  jira: 'Issues',
  notion: 'Pages',
}

const SECTION_KEYS = new Set<string>(HOME_SECTIONS.map(({ key }) => key))

export function sectionOrder(layout: HomeLayout): HomeSection[] {
  const order: HomeSection[] = []
  for (const key of layout.order ?? [])
    if (SECTION_KEYS.has(key) && !order.includes(key)) order.push(key)
  HOME_SECTIONS.forEach(({ key }, index) => {
    if (order.includes(key)) return
    const before = HOME_SECTIONS[index - 1]?.key
    const at = before ? order.indexOf(before) : -1
    order.splice(at + 1, 0, key)
  })
  return order
}

export const sectionWidth = (layout: HomeLayout, key: HomeSection): SectionWidth =>
  layout.widths?.[key] ?? SECTION_WIDTH[key]

export function widened(layout: HomeLayout, key: HomeSection, width: SectionWidth): HomeLayout {
  const widths = { ...layout.widths }
  if (width === SECTION_WIDTH[key]) delete widths[key]
  else widths[key] = width
  const next: HomeLayout = { ...layout, widths }
  if (!Object.keys(widths).length) delete next.widths
  return next
}

export function reordered(layout: HomeLayout, shown: HomeSection[]): HomeLayout {
  const visible = new Set(shown)
  const queue = [...shown]
  const order = sectionOrder(layout).map((key) => (visible.has(key) ? queue.shift()! : key))
  return { ...layout, order }
}

export const sectionOn = (layout: HomeLayout, key: HomeSection) =>
  layout.sections[key] ?? (key === 'tasks' ? layout.today.task : undefined) ?? true

export const sectionChosen = (layout: HomeLayout, key: HomeSection) =>
  (layout.sections[key] ?? (key === 'tasks' ? layout.today.task : undefined)) === true

export const todayOn = (layout: HomeLayout, key: string) =>
  layout.today[key] ?? TODAY_DEFAULTS[key] ?? false

export const layoutKey = (userId: string) => `agnes.home.layout.${userId || 'me'}`

const isFlags = (value: unknown): value is Record<string, boolean> =>
  !!value &&
  typeof value === 'object' &&
  !Array.isArray(value) &&
  Object.values(value).every((v) => typeof v === 'boolean')

const isWidths = (value: unknown): value is Partial<Record<HomeSection, SectionWidth>> =>
  !!value &&
  typeof value === 'object' &&
  !Array.isArray(value) &&
  Object.entries(value).every(
    ([key, width]) => SECTION_KEYS.has(key) && (width === 'half' || width === 'full'),
  )

export function parseLayout(value: unknown): HomeLayout {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return DEFAULT_LAYOUT
  const parsed = value as Partial<HomeLayout>
  const order = Array.isArray(parsed.order)
    ? parsed.order.filter((key): key is HomeSection => SECTION_KEYS.has(key))
    : []
  const widths = isWidths(parsed.widths) ? parsed.widths : {}
  return {
    sections: isFlags(parsed.sections) ? parsed.sections : {},
    today: isFlags(parsed.today) ? parsed.today : {},
    ...(order.length ? { order } : {}),
    ...(Object.keys(widths).length ? { widths } : {}),
  }
}

export function readLayout(userId: string): HomeLayout {
  try {
    const raw = localStorage.getItem(layoutKey(userId))
    return raw ? parseLayout(JSON.parse(raw)) : DEFAULT_LAYOUT
  } catch {
    return DEFAULT_LAYOUT
  }
}

export const isDefaultLayout = (layout: HomeLayout) =>
  Object.keys(layout.sections).length + Object.keys(layout.today).length === 0 &&
  !layout.order?.length &&
  !Object.keys(layout.widths ?? {}).length

export function writeLayout(userId: string, layout: HomeLayout) {
  try {
    if (isDefaultLayout(layout)) localStorage.removeItem(layoutKey(userId))
    else localStorage.setItem(layoutKey(userId), JSON.stringify(layout))
  } catch {
    return
  }
}

export function toggled(layout: HomeLayout, key: string, on: boolean): HomeLayout {
  if (key.startsWith('section:')) {
    const section = key.slice('section:'.length) as HomeSection
    return { ...layout, sections: { ...layout.sections, [section]: on } }
  }
  return { ...layout, today: { ...layout.today, [key]: on } }
}

export interface HomeLayoutStore {
  read: (userId: string) => HomeLayout
  write: (userId: string, layout: HomeLayout) => void
}

export const localLayoutStore: HomeLayoutStore = { read: readLayout, write: writeLayout }

export const LAYOUT_VERSION = 1
export const LAYOUT_SAVE_DELAY_MS = 600

export interface SavedLayout {
  layout?: Record<string, unknown> | null
  updated_at?: string | null
}

export interface RemoteLayoutStore {
  load: () => Promise<SavedLayout>
  save: (layout: Record<string, unknown>) => Promise<SavedLayout>
  clear: () => Promise<unknown>
}

export interface LayoutSync {
  at: string | null
  dirty: boolean
}

const syncKey = (userId: string) => `${layoutKey(userId)}.sync`

export function readSync(userId: string): LayoutSync {
  try {
    const raw = localStorage.getItem(syncKey(userId))
    const parsed = raw ? (JSON.parse(raw) as Partial<LayoutSync>) : null
    if (parsed && typeof parsed === 'object')
      return {
        at: typeof parsed.at === 'string' ? parsed.at : null,
        dirty: parsed.dirty === true,
      }
  } catch {
    return { at: null, dirty: !isDefaultLayout(readLayout(userId)) }
  }
  return { at: null, dirty: !isDefaultLayout(readLayout(userId)) }
}

export function writeSync(userId: string, sync: LayoutSync) {
  try {
    localStorage.setItem(syncKey(userId), JSON.stringify(sync))
  } catch {
    return
  }
}

export const toSaved = (layout: HomeLayout): Record<string, unknown> => ({
  version: LAYOUT_VERSION,
  ...layout,
})

const timeOf = (value: string | null | undefined) => (value ? Date.parse(value) || 0 : 0)

export type Reconcile =
  | { kind: 'keep' }
  | { kind: 'take'; layout: HomeLayout; at: string | null }
  | { kind: 'push' }
  | { kind: 'clear' }

export function reconcileLayout(
  local: HomeLayout,
  sync: LayoutSync,
  saved: SavedLayout,
): Reconcile {
  const remote = saved.layout ? parseLayout(saved.layout) : null
  const changedElsewhere = timeOf(saved.updated_at) > timeOf(sync.at)
  if (!remote) {
    if (isDefaultLayout(local)) return { kind: 'keep' }
    if (sync.dirty || !sync.at) return { kind: 'push' }
    return { kind: 'take', layout: DEFAULT_LAYOUT, at: null }
  }
  if (changedElsewhere || !sync.dirty) {
    if (JSON.stringify(remote) === JSON.stringify(local) && (saved.updated_at ?? null) === sync.at)
      return { kind: 'keep' }
    return { kind: 'take', layout: remote, at: saved.updated_at ?? null }
  }
  return isDefaultLayout(local) ? { kind: 'clear' } : { kind: 'push' }
}

export function useHomeLayout(
  userId: string,
  remote?: RemoteLayoutStore,
  store: HomeLayoutStore = localLayoutStore,
) {
  const [layout, setLayout] = useState(() => store.read(userId))
  const latest = useRef(layout)
  const online = useRef(false)
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null)
  const pending = useRef(false)

  const push = useCallback(
    (next: HomeLayout) => {
      if (!remote || !online.current) return
      const request = isDefaultLayout(next)
        ? remote.clear().then((): SavedLayout => ({}))
        : remote.save(toSaved(next))
      request.then(
        (saved) => {
          if (latest.current !== next) return
          writeSync(userId, { at: saved.updated_at ?? null, dirty: false })
        },
        () => {
          online.current = false
        },
      )
    },
    [remote, userId],
  )

  useEffect(() => {
    if (!remote) return
    let live = true
    online.current = false
    remote.load().then(
      (saved) => {
        if (!live) return
        online.current = true
        const local = latest.current
        const sync = readSync(userId)
        const plan = reconcileLayout(local, sync, saved)
        if (plan.kind === 'take') {
          latest.current = plan.layout
          setLayout(plan.layout)
          store.write(userId, plan.layout)
          writeSync(userId, { at: plan.at, dirty: false })
        } else if (plan.kind === 'push' || plan.kind === 'clear') push(local)
        else if (!sync.at && saved.updated_at)
          writeSync(userId, { at: saved.updated_at, dirty: false })
      },
      () => {
        online.current = false
      },
    )
    return () => {
      live = false
    }
  }, [remote, userId, store, push])

  useEffect(
    () => () => {
      if (timer.current) clearTimeout(timer.current)
      if (pending.current) push(latest.current)
      pending.current = false
    },
    [push],
  )

  const update = useCallback(
    (next: HomeLayout) => {
      latest.current = next
      setLayout(next)
      store.write(userId, next)
      writeSync(userId, { at: readSync(userId).at, dirty: true })
      if (!remote) return
      if (timer.current) clearTimeout(timer.current)
      pending.current = true
      timer.current = setTimeout(
        () => {
          timer.current = null
          pending.current = false
          push(next)
        },
        isDefaultLayout(next) ? 0 : LAYOUT_SAVE_DELAY_MS,
      )
    },
    [userId, store, remote, push],
  )
  return { layout, update }
}

export function comingSources(connections: ConnectionSource[] | null | undefined) {
  const seen = new Set<string>()
  return (connections ?? []).flatMap((source) => {
    const slug = source.catalog_slug ?? ''
    if (!COMING[slug] || source.offered === false || seen.has(slug)) return []
    seen.add(slug)
    const name = source.display_name || source.name
    return [{ key: `more:${slug}`, label: `${COMING[slug]} · ${name}`, name }]
  })
}

export function todaySources(
  layout: HomeLayout,
  connections: ConnectionSource[] | null | undefined,
): LandingToggle[] {
  return [
    { key: 'runs', label: 'Agent runs', checked: todayOn(layout, 'runs') },
    {
      key: 'meeting',
      label: 'Meetings · Google Calendar',
      checked: todayOn(layout, 'meeting'),
    },
    ...comingSources(connections).map((source) => ({
      key: source.key,
      label: source.label,
      description: `Coming with ${source.name}`,
      checked: false,
      disabled: true,
    })),
  ]
}

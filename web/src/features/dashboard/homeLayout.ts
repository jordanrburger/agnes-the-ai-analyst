import { useCallback, useEffect, useRef, useState } from 'react'
import type { ConnectionSource } from '../my-connections/api'
import type { LandingToggle } from '../../patterns/LandingPage'
import { ALL_FEATURES, type HomeFeatures } from './api'

export type HomeSection =
  | 'numbers'
  | 'needs'
  | 'today'
  | 'tasks'
  | 'new'
  | 'pickup'
  | 'done'
  | 'triage'

export interface HomeLayout {
  sections: Partial<Record<HomeSection, boolean>>
  today: Partial<Record<string, boolean>>
  order?: HomeSection[]
  column?: HomeSection[]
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
  done: 'full',
  triage: 'full',
}

export const HOME_SECTIONS: { key: HomeSection; label: string; description: string }[] = [
  { key: 'numbers', label: 'Your numbers', description: 'Live numbers you pinned from artifacts' },
  {
    key: 'needs',
    label: 'Needs you',
    description: 'Approvals, failed runs and questions waiting on you',
  },
  { key: 'today', label: 'Today', description: 'Your meetings and agent runs for today' },
  { key: 'tasks', label: 'Tasks', description: 'Your open tasks from Linear' },
  { key: 'new', label: 'New for you', description: 'Unread updates from your Inbox' },
  { key: 'pickup', label: 'Your artifacts', description: 'Artifacts you made, last edited first' },
]

const ARTIFACT_SECTIONS: ReadonlySet<HomeSection> = new Set(['numbers', 'pickup'])

export const COLUMN_SECTIONS: readonly HomeSection[] = ['triage', 'numbers', 'done', 'pickup']

const DONE_SECTION = {
  key: 'done' as const,
  label: 'Done for you',
  description: 'What your agents finished this week, newest first',
}

const TRIAGE_SECTION = {
  key: 'triage' as const,
  label: 'Needs an admin',
  description: 'What any admin could pick up: access, connections, agents and reviews',
}

export function columnOrder(layout: HomeLayout): HomeSection[] {
  const saved = (layout.column ?? []).filter(
    (key, index, all) => COLUMN_SECTIONS.includes(key) && all.indexOf(key) === index,
  )
  return COLUMN_SECTIONS.reduce<HomeSection[]>((order, key, index) => {
    if (order.includes(key)) return order
    const before = COLUMN_SECTIONS[index - 1]
    const at = before ? order.indexOf(before) : -1
    return [...order.slice(0, at + 1), key, ...order.slice(at + 1)]
  }, saved)
}

export const sectionAvailable = (features: HomeFeatures, key: HomeSection) =>
  (features.artifacts || !ARTIFACT_SECTIONS.has(key)) && (key !== 'done' || features.agents)

export const availableSections = (features: HomeFeatures) =>
  HOME_SECTIONS.filter(({ key }) => sectionAvailable(features, key))

export const sectionDescription = (key: HomeSection) =>
  [...HOME_SECTIONS, DONE_SECTION, TRIAGE_SECTION].find((section) => section.key === key)
    ?.description ?? ''

export type LayoutPreset = 'day' | 'numbers' | 'inbox'

export const LAYOUT_PRESETS: {
  key: LayoutPreset
  label: string
  description: string
  plainDescription?: string
  order: HomeSection[]
  widths: Record<HomeSection, SectionWidth>
}[] = [
  {
    key: 'day',
    label: 'My day',
    description: 'Today and what needs you on top, then tasks and numbers',
    plainDescription: 'Today and what needs you on top, then tasks and updates',
    order: ['today', 'needs', 'tasks', 'new', 'numbers', 'pickup'],
    widths: {
      today: 'half',
      needs: 'half',
      tasks: 'half',
      new: 'half',
      numbers: 'full',
      pickup: 'full',
      done: 'full',
      triage: 'full',
    },
  },
  {
    key: 'numbers',
    label: 'Numbers first',
    description: 'Your numbers and your artifacts on top, the day below',
    order: ['numbers', 'pickup', 'needs', 'today', 'tasks', 'new'],
    widths: {
      numbers: 'full',
      pickup: 'full',
      needs: 'half',
      today: 'half',
      tasks: 'half',
      new: 'half',
      done: 'full',
      triage: 'full',
    },
  },
  {
    key: 'inbox',
    label: 'Inbox zero',
    description: 'What needs you and what’s new first, everything else after',
    order: ['needs', 'new', 'today', 'tasks', 'numbers', 'pickup'],
    widths: {
      needs: 'half',
      new: 'half',
      today: 'half',
      tasks: 'half',
      numbers: 'full',
      pickup: 'full',
      done: 'full',
      triage: 'full',
    },
  },
]

export function withPreset(layout: HomeLayout, key: LayoutPreset): HomeLayout {
  const preset = LAYOUT_PRESETS.find((p) => p.key === key)
  if (!preset) return layout
  const sections = Object.fromEntries(
    Object.entries(layout.sections).filter(([, on]) => on !== false),
  )
  let next: HomeLayout = { ...layout, sections, order: [...preset.order] }
  delete next.widths
  for (const section of preset.order) next = widened(next, section, preset.widths[section])
  return next
}

export function layoutPresets(features: HomeFeatures) {
  if (features.artifacts) return LAYOUT_PRESETS
  return LAYOUT_PRESETS.filter(
    (preset) => preset.order[0] && sectionAvailable(features, preset.order[0]),
  ).map((preset) => ({ ...preset, description: preset.plainDescription ?? preset.description }))
}

export function presetOf(
  layout: HomeLayout,
  features: HomeFeatures = ALL_FEATURES,
): LayoutPreset | undefined {
  const shown = (key: HomeSection) => sectionAvailable(features, key)
  if (HOME_SECTIONS.some(({ key }) => shown(key) && !sectionOn(layout, key))) return undefined
  const order = sectionOrder(layout).filter(shown)
  return layoutPresets(features).find((preset) => {
    const wanted = preset.order.filter(shown)
    return (
      wanted.every((key, i) => order[i] === key) &&
      wanted.every((key) => sectionWidth(layout, key) === preset.widths[key])
    )
  })?.key
}

export const sectionLabel = (key: HomeSection) =>
  [...HOME_SECTIONS, DONE_SECTION, TRIAGE_SECTION].find((section) => section.key === key)?.label ??
  key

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

export function columnReordered(layout: HomeLayout, shown: HomeSection[]): HomeLayout {
  const rest = columnOrder(layout).filter((key) => !shown.includes(key))
  const column = [...shown, ...rest]
  if (column.every((key, index) => key === COLUMN_SECTIONS[index])) {
    return Object.fromEntries(
      Object.entries(layout).filter(([key]) => key !== 'column'),
    ) as HomeLayout
  }
  return { ...layout, column }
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
  const column = Array.isArray(parsed.column)
    ? parsed.column.filter((key): key is HomeSection => COLUMN_SECTIONS.includes(key))
    : []
  const widths = isWidths(parsed.widths) ? parsed.widths : {}
  return {
    sections: isFlags(parsed.sections) ? parsed.sections : {},
    today: isFlags(parsed.today) ? parsed.today : {},
    ...(order.length ? { order } : {}),
    ...(column.length ? { column } : {}),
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
  !layout.column?.length &&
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
  save: (layout: Record<string, unknown>, ifUpdatedAt: string | null) => Promise<SavedLayout>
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

export const RETRY_DELAYS_MS = [2_000, 5_000, 15_000]

const UNAVAILABLE = new Set([401, 403, 404, 405, 501])

const statusOf = (error: unknown) =>
  error && typeof error === 'object' && 'status' in error && typeof error.status === 'number'
    ? error.status
    : 0

const sameLayout = (a: HomeLayout, b: HomeLayout) => JSON.stringify(a) === JSON.stringify(b)

function mergeFlags<T>(
  base: Partial<Record<string, T>> | undefined,
  local: Partial<Record<string, T>> | undefined,
  server: Partial<Record<string, T>> | undefined,
) {
  const out: Partial<Record<string, T>> = { ...server }
  const before = base ?? {}
  const after = local ?? {}
  for (const key of new Set([...Object.keys(before), ...Object.keys(after)])) {
    if (before[key] === after[key]) continue
    if (after[key] === undefined) delete out[key]
    else out[key] = after[key]
  }
  return out
}

export function mergeLayout(base: HomeLayout, local: HomeLayout, server: HomeLayout): HomeLayout {
  const orderChanged = JSON.stringify(base.order ?? []) !== JSON.stringify(local.order ?? [])
  const columnChanged = JSON.stringify(base.column ?? []) !== JSON.stringify(local.column ?? [])
  return parseLayout({
    sections: mergeFlags(base.sections, local.sections, server.sections),
    today: mergeFlags(base.today, local.today, server.today),
    order: orderChanged ? local.order : server.order,
    column: columnChanged ? local.column : server.column,
    widths: mergeFlags(base.widths, local.widths, server.widths),
  })
}

export function useHomeLayout(
  userId: string,
  remote?: RemoteLayoutStore,
  store: HomeLayoutStore = localLayoutStore,
) {
  const [layout, setLayout] = useState(() => store.read(userId))
  const latest = useRef(layout)
  const edit = useRef<((next: HomeLayout) => void) | null>(null)

  useEffect(() => {
    let live = true
    const s = {
      loaded: false,
      loading: false,
      disabled: !remote,
      inflight: false,
      touched: false,
      attempt: 0,
      base: readSync(userId).at,
      synced: latest.current,
      debounce: null as ReturnType<typeof setTimeout> | null,
      retry: null as ReturnType<typeof setTimeout> | null,
    }
    const apply = (next: HomeLayout) => {
      latest.current = next
      if (live) setLayout(next)
      store.write(userId, next)
    }
    const stopRetry = () => {
      if (s.retry) clearTimeout(s.retry)
      s.retry = null
    }
    const failed = (error: unknown, again: () => void) => {
      if (UNAVAILABLE.has(statusOf(error))) {
        s.disabled = true
        return
      }
      const delay = RETRY_DELAYS_MS[s.attempt]
      if (delay === undefined || !live) return
      s.attempt += 1
      stopRetry()
      s.retry = setTimeout(() => {
        s.retry = null
        again()
      }, delay)
    }
    const confirmed = (at: string | null, layout: HomeLayout) => {
      s.base = at
      s.synced = layout
      const dirty = !sameLayout(latest.current, layout)
      if (!dirty) s.touched = false
      writeSync(userId, { at, dirty })
      return dirty
    }
    const flush = () => {
      if (s.debounce) clearTimeout(s.debounce)
      s.debounce = null
      if (!remote || s.disabled) return
      if (!s.loaded) return load()
      if (s.inflight) return
      const sent = latest.current
      s.inflight = true
      const request = isDefaultLayout(sent)
        ? remote.clear().then((): SavedLayout => ({}))
        : remote.save(toSaved(sent), s.base)
      request.then(
        (saved) => {
          s.inflight = false
          s.attempt = 0
          if (confirmed(saved.updated_at ?? null, sent) && live) flush()
        },
        (error: unknown) => {
          s.inflight = false
          if (statusOf(error) !== 409) return failed(error, flush)
          s.loaded = false
          load()
        },
      )
    }
    const load = () => {
      if (!remote || s.disabled || s.loading || !live) return
      s.loading = true
      remote.load().then(
        (saved) => {
          s.loading = false
          if (!live) return
          s.attempt = 0
          s.loaded = true
          const server = saved.layout ? parseLayout(saved.layout) : DEFAULT_LAYOUT
          const at = saved.updated_at ?? null
          if (s.touched && at !== s.base) {
            const merged = mergeLayout(s.synced, latest.current, server)
            if (!sameLayout(merged, latest.current)) apply(merged)
            if (confirmed(at, server)) flush()
            return
          }
          const plan = reconcileLayout(latest.current, { ...readSync(userId), at: s.base }, saved)
          if (plan.kind === 'take') {
            apply(plan.layout)
            confirmed(plan.at, plan.layout)
          } else if (plan.kind === 'keep') confirmed(at, latest.current)
          else {
            s.base = at
            s.synced = server
            s.touched = true
            flush()
          }
        },
        (error: unknown) => {
          s.loading = false
          failed(error, load)
        },
      )
    }
    const resume = () => {
      s.attempt = 0
      stopRetry()
      if (!s.loaded) load()
      else if (!sameLayout(latest.current, s.synced)) flush()
    }
    const onStorage = (event: StorageEvent) => {
      if (event.key === layoutKey(userId)) {
        const next = store.read(userId)
        if (sameLayout(next, latest.current)) return
        if (s.debounce) clearTimeout(s.debounce)
        s.debounce = null
        s.touched = false
        latest.current = next
        setLayout(next)
      } else if (event.key === syncKey(userId)) {
        const sync = readSync(userId)
        if (sync.dirty || sync.at === s.base) return
        s.base = sync.at
        s.synced = latest.current
        s.touched = false
      }
    }
    edit.current = (next) => {
      apply(next)
      writeSync(userId, { at: s.base, dirty: true })
      s.touched = true
      s.attempt = 0
      stopRetry()
      if (!remote || s.disabled) return
      if (!s.loaded) return load()
      if (s.debounce) clearTimeout(s.debounce)
      s.debounce = setTimeout(flush, isDefaultLayout(next) ? 0 : LAYOUT_SAVE_DELAY_MS)
    }
    window.addEventListener('storage', onStorage)
    window.addEventListener('online', resume)
    load()
    return () => {
      const pending = s.debounce !== null
      live = false
      edit.current = null
      stopRetry()
      window.removeEventListener('storage', onStorage)
      window.removeEventListener('online', resume)
      if (pending) flush()
    }
  }, [remote, userId, store])

  const update = useCallback(
    (next: HomeLayout) => {
      if (edit.current) return edit.current(next)
      latest.current = next
      setLayout(next)
      store.write(userId, next)
      writeSync(userId, { at: readSync(userId).at, dirty: true })
    },
    [userId, store],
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

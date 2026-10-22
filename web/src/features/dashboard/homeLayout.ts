import { useCallback, useState } from 'react'
import type { ConnectionSource } from '../my-connections/api'
import type { LandingToggleGroup } from '../../patterns'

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

export function moved(layout: HomeLayout, key: string, to: number): HomeLayout {
  const section = key.slice('section:'.length) as HomeSection
  const order = sectionOrder(layout).filter((k) => k !== section)
  const at = Math.max(0, Math.min(to, order.length))
  order.splice(at, 0, section)
  return { ...layout, order }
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

export function readLayout(userId: string): HomeLayout {
  try {
    const raw = localStorage.getItem(layoutKey(userId))
    if (!raw) return DEFAULT_LAYOUT
    const parsed = JSON.parse(raw) as Partial<HomeLayout>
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
  } catch {
    return DEFAULT_LAYOUT
  }
}

export function writeLayout(userId: string, layout: HomeLayout) {
  try {
    if (
      Object.keys(layout.sections).length + Object.keys(layout.today).length === 0 &&
      !layout.order?.length &&
      !Object.keys(layout.widths ?? {}).length
    )
      localStorage.removeItem(layoutKey(userId))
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

export function useHomeLayout(userId: string) {
  const [layout, setLayout] = useState(() => readLayout(userId))
  const update = useCallback(
    (next: HomeLayout) => {
      setLayout(next)
      writeLayout(userId, next)
    },
    [userId],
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

export function customizeGroups(
  layout: HomeLayout,
  connections: ConnectionSource[] | null | undefined,
): LandingToggleGroup[] {
  return [
    {
      title: 'Sections',
      description: 'Drag to change the order.',
      orderable: true,
      items: sectionOrder(layout).map((key) => ({
        key: `section:${key}`,
        label: sectionLabel(key),
        checked: sectionOn(layout, key),
      })),
    },
    {
      title: 'Show in Today',
      items: [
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
      ],
    },
  ]
}

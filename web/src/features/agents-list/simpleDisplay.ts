import { ORDER_LABELS } from '../../patterns/indexDisplay'
export type SimpleOrder = 'activity' | 'name'

export interface SimpleDisplay {
  order: SimpleOrder
  topics: boolean
  done: boolean
  preview: boolean
}

export interface SimpleDisplaySearch {
  order?: string
  topics?: string
  done?: string
  preview?: string
}

export const DEFAULT_SIMPLE_DISPLAY: SimpleDisplay = {
  order: 'activity',
  topics: true,
  done: false,
  preview: true,
}

export const SIMPLE_ORDERINGS = [
  { value: 'activity', label: ORDER_LABELS.activity },
  { value: 'name', label: ORDER_LABELS.name },
] as const

export const SIMPLE_FIELDS = [
  { key: 'topics', label: 'Topics' },
  { key: 'done', label: 'Done topics' },
  { key: 'preview', label: 'Last message' },
] as const

type FieldKey = (typeof SIMPLE_FIELDS)[number]['key']

export const SIMPLE_DISPLAY_KEY = 'agnes.agents.display'
const DISPLAY_PARAMS = ['order', 'topics', 'done', 'preview'] as const

function rememberedSearch(): SimpleDisplaySearch {
  try {
    const parsed: unknown = JSON.parse(window.localStorage.getItem(SIMPLE_DISPLAY_KEY) ?? '{}')
    if (!parsed || typeof parsed !== 'object') return {}
    const raw = parsed as Record<string, unknown>
    return Object.fromEntries(
      DISPLAY_PARAMS.filter((key) => typeof raw[key] === 'string').map((key) => [key, raw[key]]),
    )
  } catch {
    return {}
  }
}

export function rememberSimpleDisplay(display: SimpleDisplay) {
  try {
    window.localStorage.setItem(SIMPLE_DISPLAY_KEY, JSON.stringify(simpleDisplaySearch(display)))
  } catch {
    return
  }
}

export function readSimpleDisplay(search: SimpleDisplaySearch): SimpleDisplay {
  const named = DISPLAY_PARAMS.some((key) => search[key] !== undefined)
  return displayFrom(named ? search : rememberedSearch())
}

function displayFrom(search: SimpleDisplaySearch): SimpleDisplay {
  return {
    order: search.order === 'name' ? 'name' : 'activity',
    topics: search.topics !== 'hide',
    done: search.topics !== 'hide' && search.done === 'show',
    preview: search.preview !== 'hide',
  }
}

export function simpleDisplaySearch(display: SimpleDisplay): SimpleDisplaySearch {
  return {
    order: display.order === 'name' ? 'name' : undefined,
    topics: display.topics ? undefined : 'hide',
    done: display.done ? 'show' : undefined,
    preview: display.preview ? undefined : 'hide',
  }
}

export function simpleDisplayChanged(display: SimpleDisplay): boolean {
  return (
    display.order !== DEFAULT_SIMPLE_DISPLAY.order ||
    display.topics !== DEFAULT_SIMPLE_DISPLAY.topics ||
    display.done !== DEFAULT_SIMPLE_DISPLAY.done ||
    display.preview !== DEFAULT_SIMPLE_DISPLAY.preview
  )
}

export function shownFields(display: SimpleDisplay): FieldKey[] {
  return SIMPLE_FIELDS.map((f) => f.key).filter((key) => display[key])
}

export function withShownFields(display: SimpleDisplay, shown: readonly string[]): SimpleDisplay {
  return {
    ...display,
    topics: shown.includes('topics'),
    done: shown.includes('topics') && shown.includes('done'),
    preview: shown.includes('preview'),
  }
}

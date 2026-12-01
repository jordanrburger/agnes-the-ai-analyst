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
  { value: 'activity', label: 'Recent activity' },
  { value: 'name', label: 'Name' },
] as const

export const SIMPLE_FIELDS = [
  { key: 'topics', label: 'Topics' },
  { key: 'done', label: 'Done topics' },
  { key: 'preview', label: 'Last message' },
] as const

type FieldKey = (typeof SIMPLE_FIELDS)[number]['key']

export function readSimpleDisplay(search: SimpleDisplaySearch): SimpleDisplay {
  return {
    order: search.order === 'name' ? 'name' : 'activity',
    topics: search.topics !== 'hide',
    done: search.done === 'show',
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
    done: shown.includes('done'),
    preview: shown.includes('preview'),
  }
}

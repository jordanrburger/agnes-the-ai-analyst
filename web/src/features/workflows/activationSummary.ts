import { pluralize } from '../../patterns/pluralize'
import type { ResourceKind } from '../../patterns'
import { humanize, isObj, list, type StepTitles } from './present'
import type { Disclosure, DisclosurePlace, DisclosureSharing, DisclosureSource } from './types'

const LEVELS: ReadonlySet<string> = new Set(['private', 'groups', 'everyone', 'public'])
const DATA_PREFIX = 'data:'

function sourceOf(raw: unknown): DisclosureSource | null {
  if (!isObj(raw) || typeof raw.kind !== 'string') return null
  const value = typeof raw.value === 'string' ? raw.value : ''
  const label = typeof raw.label === 'string' && raw.label !== '' ? raw.label : value
  return { kind: raw.kind, value, label }
}

function sharingOf(raw: unknown): DisclosureSharing | null {
  if (!isObj(raw) || typeof raw.level !== 'string' || !LEVELS.has(raw.level)) return null
  return {
    level: raw.level as DisclosureSharing['level'],
    groups: list(raw.groups).filter((name): name is string => typeof name === 'string'),
    people: typeof raw.people === 'number' ? raw.people : null,
  }
}

function placeOf(raw: unknown, title: unknown, sharing: unknown): DisclosurePlace | null {
  if (!isObj(raw) || typeof raw.kind !== 'string') return null
  return {
    kind: raw.kind,
    value: typeof raw.value === 'string' ? raw.value : '',
    title: typeof title === 'string' && title !== '' ? title : null,
    sharing: sharingOf(sharing),
  }
}

export function parseDisclosures(disclosure: unknown): Disclosure[] {
  if (!isObj(disclosure)) return []
  const grouped = Array.isArray(disclosure.acknowledgements)
  const entries = list(grouped ? disclosure.acknowledgements : disclosure.acknowledgements_required)
  return entries.flatMap((entry) => {
    if (!isObj(entry)) return []
    const id = grouped ? entry.acknowledgement_id : entry.pair_id
    if (typeof id !== 'string' || typeof entry.text !== 'string') return []
    const sources = (grouped ? list(entry.sources) : [entry.source]).flatMap((raw) => {
      const parsed = sourceOf(raw)
      return parsed ? [parsed] : []
    })
    return [
      {
        id,
        text: entry.text,
        destination: placeOf(entry.destination, entry.destination_title, entry.destination_sharing),
        sources,
      },
    ]
  })
}

type Nouns = readonly [one: string, many: string]

const SOURCE_NOUNS: Record<string, Nouns> = {
  agnes_table: ['table', 'tables'],
  collection: ['collection', 'collections'],
  slack_channel: ['Slack channel', 'Slack channels'],
  linear_project: ['Linear project', 'Linear projects'],
  web: ['web page', 'web pages'],
  connection: ['connection', 'connections'],
}
const ANY_SOURCE: Nouns = ['source', 'sources']

const SOURCE_CHIPS: Record<string, ResourceKind> = {
  agnes_table: 'table',
  collection: 'collection',
  connection: 'connection',
}

interface PlaceWords {
  nouns: Nouns
  verb: string
  exposure: readonly [one: string, many: string]
}

const PLACE_WORDS: Record<string, PlaceWords> = {
  artifact: {
    nouns: ['artifact', 'artifacts'],
    verb: 'may appear in',
    exposure: [
      'Anyone who can open this artifact could read that data.',
      'Anyone who can open these artifacts could read that data.',
    ],
  },
  slack_channel: {
    nouns: ['Slack channel', 'Slack channels'],
    verb: 'may appear in',
    exposure: [
      'Anyone who can read this channel could see that data.',
      'Anyone who can read these channels could see that data.',
    ],
  },
  linear_issue: {
    nouns: ['Linear issue', 'Linear issues'],
    verb: 'may appear in',
    exposure: [
      'Anyone who can see this issue could read that data.',
      'Anyone who can see these issues could read that data.',
    ],
  },
  jira_project: {
    nouns: ['Jira project', 'Jira projects'],
    verb: 'may appear in',
    exposure: [
      'Anyone who can see this project could read that data.',
      'Anyone who can see these projects could read that data.',
    ],
  },
  email: {
    nouns: ['recipient', 'recipients'],
    verb: 'may be emailed to',
    exposure: [
      'That recipient would receive that data.',
      'Each recipient would receive that data.',
    ],
  },
  phone: {
    nouns: ['phone number', 'phone numbers'],
    verb: 'may be said in calls to',
    exposure: ['Whoever answers could hear that data.', 'Whoever answers could hear that data.'],
  },
  connection: {
    nouns: ['connection', 'connections'],
    verb: 'may go out through',
    exposure: [
      'People with access wherever its tool puts it could see that data.',
      'People with access wherever their tools put it could see that data.',
    ],
  },
  people: {
    nouns: ['list of people', 'lists of people'],
    verb: 'may be sent to',
    exposure: [
      'Everyone on that list would receive that data.',
      'Everyone on those lists would receive that data.',
    ],
  },
}

const ANY_PLACE: PlaceWords = {
  nouns: ['place', 'places'],
  verb: 'may appear in',
  exposure: [
    'Anyone who can open this place could read that data.',
    'Anyone who can open these places could read that data.',
  ],
}

export interface ReachSource {
  key: string
  chip: ResourceKind
  name: string
  id: string
}

export interface ReachPlace {
  key: string
  chip: ResourceKind
  page: boolean
  name: string
  id: string
  hidden: boolean
  sharing: DisclosureSharing | null
  note: string | null
  sources: ReachSource[]
}

export interface DataReach {
  sources: ReachSource[]
  places: ReachPlace[]
  sourcesLead: string
  sourcesCount: string
  placesCount: string
  exposure: string
  foldLabel: string
  confirm: string
}

function isList(place: DisclosurePlace): boolean {
  return place.value.startsWith(DATA_PREFIX)
}

function placeKind(place: DisclosurePlace): string {
  return isList(place) ? 'people' : place.kind
}

function reachSource(source: DisclosureSource): ReachSource {
  const name = source.kind === 'email_reply' ? `Replies from ${source.label}` : source.label
  return {
    key: `${source.kind}\u0000${source.value}`,
    chip: SOURCE_CHIPS[source.kind] ?? 'data',
    name: name || 'Not set',
    id: source.value,
  }
}

function reachPlace(item: Disclosure, place: DisclosurePlace, titles: StepTitles): ReachPlace {
  const sources = uniqueSources(item.sources.map(reachSource))
  const base = { key: item.id, id: place.value, sources, sharing: null, hidden: false, note: null }
  if (place.kind === 'artifact')
    return {
      ...base,
      chip: 'recipe',
      page: true,
      name: place.title ?? (place.sharing ? 'Untitled artifact' : "An artifact you can't open"),
      hidden: place.title === null && !place.sharing,
      sharing: place.sharing,
      note:
        place.title === null && !place.sharing
          ? "You can't see who can open it"
          : place.sharing
            ? null
            : 'Who can open it could not be read',
    }
  if (isList(place)) {
    const step = place.value.slice(DATA_PREFIX.length)
    return {
      ...base,
      chip: 'group',
      page: false,
      name: `People that ${titles.get(step) ?? humanize(step)} finds`,
      note: `Up to its maximum per run, by ${place.kind === 'phone' ? 'phone call' : 'email'}, on a list a person approves each run`,
    }
  }
  return { ...base, chip: 'connection', page: false, name: place.value || 'Not set' }
}

function uniqueSources(sources: readonly ReachSource[]): ReachSource[] {
  const seen = new Map<string, ReachSource>()
  for (const source of sources) if (!seen.has(source.key)) seen.set(source.key, source)
  return [...seen.values()]
}

function oneKind<T>(kinds: readonly string[], table: Record<string, T>, fallback: T): T {
  const distinct = new Set(kinds)
  if (distinct.size !== 1) return fallback
  return table[[...distinct][0]!] ?? fallback
}

function these(count: number, [one, many]: Nouns): string {
  return count === 1 ? `this ${one}` : `these ${many}`
}

export function dataReach(items: readonly Disclosure[], titles: StepTitles): DataReach | null {
  const placed = items.flatMap((item) =>
    item.destination ? [{ item, place: item.destination }] : [],
  )
  if (placed.length === 0 || placed.length !== items.length) return null
  const places = placed.map(({ item, place }) => reachPlace(item, place, titles))
  const sources = uniqueSources(places.flatMap((place) => place.sources))
  const sourceKinds = items.flatMap((item) => item.sources.map((source) => source.kind))
  const sourceNouns = oneKind(sourceKinds, SOURCE_NOUNS, ANY_SOURCE)
  const words = oneKind(
    placed.map(({ place }) => placeKind(place)),
    PLACE_WORDS,
    ANY_PLACE,
  )
  return {
    sources,
    places,
    sourcesLead: sourceNouns === ANY_SOURCE ? 'The workflow reads data from' : 'The workflow reads',
    sourcesCount: pluralize(sources.length, sourceNouns[0], sourceNouns[1]),
    placesCount: pluralize(places.length, words.nouns[0], words.nouns[1]),
    exposure: places.length === 1 ? words.exposure[0] : words.exposure[1],
    foldLabel: `Which ${sourceNouns[1]} reach which ${words.nouns[0]}`,
    confirm: `I understand that data from ${these(sources.length, sourceNouns)} ${words.verb} ${these(
      places.length,
      words.nouns,
    )}.`,
  }
}

import type { JsonValue } from '../../api/chatFrames'
import { SERVERS, bareName } from '../chat/artifactResult'
import { isBashRowRead } from '../chat/dataLookup'
import type { ToolPart } from '../chat/model'
import { plainToolName } from '../chat/stepLabels'
import { unwrapped } from '../chat/toolText'
import type { PackageAccessCard } from './api'

type Kind = PackageAccessCard['kind']
type Destination = PackageAccessCard['destination']
type TableState = PackageAccessCard['tables'][number]['state']

const isKind = (value: unknown): value is Kind =>
  value === 'request_access' ||
  value === 'requested' ||
  value === 'link_only' ||
  value === 'nothing_restricted'

const isDestination = (value: unknown): value is Destination =>
  value === 'off' || value === 'url' || value === 'webhook'

const isState = (value: unknown): value is TableState =>
  value === 'no_access' || value === 'partial' || value === 'passthrough'

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === 'object' && value !== null && !Array.isArray(value)

const text = (value: unknown): string | null => (typeof value === 'string' && value ? value : null)

export const packageAccessCardOf = (part: ToolPart): PackageAccessCard | null => {
  if (part.state !== 'output-available' || part.result === undefined) return null
  if (!SERVERS.some((prefix) => part.tool.startsWith(prefix))) return null
  if (bareName(part.tool) !== 'package_access_offer') return null
  const out = unwrapped(part.result)
  if (!isRecord(out) || !isRecord(out.package_access_card)) return null
  const card = out.package_access_card
  const pkg = card.package
  if (!isRecord(pkg) || !Array.isArray(card.tables)) return null
  const slug = text(pkg.slug)
  const name = text(pkg.name)
  const url = text(pkg.url)
  if (!slug || !name || !url) return null
  if (!isKind(card.kind) || !isDestination(card.destination)) return null
  const tables: PackageAccessCard['tables'] = card.tables.flatMap((entry: unknown) => {
    if (!isRecord(entry)) return []
    const id = text(entry.id)
    const tableName = text(entry.name)
    if (!id || !tableName || !isState(entry.state)) return []
    return [{ id, name: tableName, state: entry.state, request: null }]
  })
  return { kind: card.kind, destination: card.destination, package: { slug, name, url }, tables }
}

export interface QueryAccessOffer {
  slug: string
  name: string
  tables: string[]
}

const RESTRICTED_LINE = /^\[restricted\] (\[.*\])\s*$/

const parsedRestricted = (line: string): Record<string, unknown>[] => {
  const json = RESTRICTED_LINE.exec(line)?.[1]
  if (!json) return []
  try {
    const parsed: unknown = JSON.parse(json)
    return Array.isArray(parsed)
      ? parsed
          .filter(isRecord)
          .map((entry) => ({ ...entry, request_access_packages: entry.packages }))
      : []
  } catch {
    return []
  }
}

const bashRestrictedEntries = (part: ToolPart, result: JsonValue): Record<string, unknown>[] => {
  if (!isBashRowRead(part)) return []
  const out = unwrapped(result)
  const printed =
    typeof out === 'string'
      ? out
      : isRecord(out)
        ? [out.stdout, out.stderr].filter((s): s is string => typeof s === 'string').join('\n')
        : ''
  return printed.split(/\r?\n/).flatMap(parsedRestricted)
}

const restrictedEntries = (part: ToolPart): Record<string, unknown>[] => {
  if (part.state !== 'output-available' || part.result === undefined) return []
  if (plainToolName(part.tool) === 'Bash') return bashRestrictedEntries(part, part.result)
  if (!SERVERS.some((prefix) => part.tool.startsWith(prefix))) return []
  const tool = bareName(part.tool)
  if (tool !== 'query' && tool !== 'describe') return []
  const out = unwrapped(part.result)
  const scope = tool === 'describe' && isRecord(out) ? out.sample : out
  if (!isRecord(scope) || !isRecord(scope.row_scope)) return []
  const restricted = scope.row_scope.restricted_tables
  return Array.isArray(restricted) ? restricted.filter(isRecord) : []
}

export const restrictedResultOf = (part: ToolPart): boolean => restrictedEntries(part).length > 0

export const noAccessResultOf = (part: ToolPart): boolean =>
  restrictedEntries(part).some((entry) => entry.state === 'no_access')

export const queryAccessOffersOf = (part: ToolPart): QueryAccessOffer[] => {
  const bySlug = new Map<string, { name: string; tables: string[] }>()
  for (const entry of restrictedEntries(part)) {
    const table = text(entry.table)
    const packages = Array.isArray(entry.request_access_packages)
      ? entry.request_access_packages
      : []
    const first = packages.find(isRecord)
    const slug = first ? text(first.slug) : null
    if (!table || !slug) continue
    const known = bySlug.get(slug)
    bySlug.set(slug, {
      name: known?.name ?? text(first?.name) ?? slug,
      tables: [...(known?.tables ?? []), table],
    })
  }
  return [...bySlug].map(([slug, { name, tables }]) => ({ slug, name, tables }))
}

export const allQueryAccessOffers = (
  parts: readonly ToolPart[],
): { key: string; offer: QueryAccessOffer }[] => {
  const covered = new Map<string, Set<string>>()
  for (const part of parts) {
    const card = packageAccessCardOf(part)
    if (!card) continue
    const known = covered.get(card.package.slug) ?? new Set<string>()
    card.tables.forEach((t) => known.add(t.id))
    covered.set(card.package.slug, known)
  }
  const merged = new Map<string, { key: string; offer: QueryAccessOffer }>()
  for (const part of parts) {
    for (const offer of queryAccessOffersOf(part)) {
      const known = merged.get(offer.slug)
      const tables = [...new Set([...(known?.offer.tables ?? []), ...offer.tables])]
      merged.set(offer.slug, {
        key: known?.key ?? `${part.tool_use_id}:${offer.slug}`,
        offer: { ...offer, tables },
      })
    }
  }
  return [...merged.values()].flatMap(({ key, offer }) => {
    const done = covered.get(offer.slug)
    const tables = done ? offer.tables.filter((t) => !done.has(t)) : offer.tables
    return tables.length > 0 ? [{ key, offer: { ...offer, tables } }] : []
  })
}

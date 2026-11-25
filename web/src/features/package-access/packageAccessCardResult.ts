import { SERVERS, bareName } from '../chat/artifactResult'
import type { ToolPart } from '../chat/model'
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

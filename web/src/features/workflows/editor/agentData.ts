import { useQuery } from '@tanstack/react-query'
import { useMemo } from 'react'
import type { ApiClient } from '../../../api/client'
import { unwrap } from '../../../api/errors'
import type { PickerItem } from '../../../patterns'
import { humanize, isObj, type Obj } from '../present'
import type { Definition } from '../types'
import { bindingEntries, collectionItems, COLLECTIONS_KEY, suggestName } from './BindingsSection'
import { namesInUse } from './structure'

export const DATA_KEY = 'data'
export const QUERIES_KEY = 'budget.queries'
export const ROWS_KEY = 'budget.rows'
export const DATA_LIMIT_KEYS: readonly string[] = [QUERIES_KEY, ROWS_KEY]
export const MAX_TABLES = 20
export const MAX_COLLECTIONS = 5

const TABLES_KEY = ['workflows', 'editor', 'catalog-tables'] as const
const NO_NAMES: ReadonlyMap<string, string> = new Map()
const BINDING_REF = /^\$bindings\.([a-z][a-z0-9_]*)$/
const NAME_MAX = 32

export interface AgentData {
  tables: string[]
  collections: string[]
}

export interface NewBinding {
  name: string
  value: Obj
}

export interface CollectionPick {
  id: string
  name: string
}

export type ChoiceState = 'loading' | 'ready' | 'failed'

export interface DataChoiceList {
  state: ChoiceState
  items: readonly PickerItem[]
}

export interface DataSourceChoices {
  tables: DataChoiceList
  collections: DataChoiceList
  queryNames: ReadonlyMap<string, string>
  retry: () => void
}

interface CatalogChoices {
  items: PickerItem[]
  queryNames: Map<string, string>
}

export interface DataRow {
  kind: 'table' | 'collection'
  value: string
  title: string
  sub: string
}

function emptyData(): AgentData {
  return { tables: [], collections: [] }
}

function strings(value: unknown): string[] | null {
  if (value === undefined || value === null) return []
  if (!Array.isArray(value) || value.some((item) => typeof item !== 'string')) return null
  return [...(value as string[])]
}

export function agentDataOf(value: unknown): AgentData | null {
  if (value === undefined || value === null) return emptyData()
  if (!isObj(value)) return null
  if (Object.keys(value).some((key) => key !== 'tables' && key !== 'collections')) return null
  const tables = strings(value.tables)
  const collections = strings(value.collections)
  return tables && collections ? { tables, collections } : null
}

export function hasData(data: AgentData): boolean {
  return data.tables.length + data.collections.length > 0
}

export function dataValue(data: AgentData): Obj | null {
  if (!hasData(data)) return null
  return {
    ...(data.tables.length > 0 ? { tables: data.tables } : {}),
    ...(data.collections.length > 0 ? { collections: data.collections } : {}),
  }
}

export function encodeData(data: AgentData): string {
  return hasData(data) ? JSON.stringify([data.tables, data.collections]) : ''
}

export function decodeData(text: string): AgentData {
  if (!text) return emptyData()
  try {
    const parsed: unknown = JSON.parse(text)
    if (!Array.isArray(parsed)) return emptyData()
    return { tables: strings(parsed[0]) ?? [], collections: strings(parsed[1]) ?? [] }
  } catch {
    return emptyData()
  }
}

function joined(current: readonly string[], more: readonly string[]): string[] {
  const out = [...current]
  for (const item of more) if (!out.includes(item)) out.push(item)
  return out
}

export function withTables(data: AgentData, ids: readonly string[]): AgentData {
  return { ...data, tables: joined(data.tables, ids) }
}

export function withoutTable(data: AgentData, id: string): AgentData {
  return { ...data, tables: data.tables.filter((each) => each !== id) }
}

export function withCollections(data: AgentData, references: readonly string[]): AgentData {
  return { ...data, collections: joined(data.collections, references) }
}

export function withoutCollection(data: AgentData, reference: string): AgentData {
  return { ...data, collections: data.collections.filter((each) => each !== reference) }
}

export function bindingNameFor(name: string): string {
  const plain = name
    .normalize('NFKD')
    .replace(/[̀-ͯ]/g, '')
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '_')
    .replace(/^_+|_+$/g, '')
  const lead = /^[a-z]/.test(plain) ? plain : plain ? `collection_${plain}` : 'collection'
  return lead.slice(0, NAME_MAX).replace(/_+$/, '')
}

export function boundCollection(
  definition: Definition | null | undefined,
  reference: string,
): { binding: string; id: string } | null {
  const name = BINDING_REF.exec(reference)?.[1]
  if (!name) return null
  const entry = bindingEntries(definition).find((each) => each.name === name)
  return entry && entry.kind === 'collection' ? { binding: name, id: entry.value } : null
}

export function collectionReferences(
  definition: Definition | null | undefined,
  picks: readonly CollectionPick[],
): { references: string[]; created: NewBinding[] } {
  const bound = new Map<string, string>()
  for (const entry of bindingEntries(definition))
    if (entry.kind === 'collection' && entry.value && !bound.has(entry.value))
      bound.set(entry.value, entry.name)
  const taken = namesInUse(definition)
  const references: string[] = []
  const created: NewBinding[] = []
  for (const pick of picks) {
    let name = bound.get(pick.id)
    if (!name) {
      name = suggestName(bindingNameFor(pick.name), taken)
      taken.add(name)
      bound.set(pick.id, name)
      created.push({ name, value: { collection: pick.id } })
    }
    const reference = `$bindings.${name}`
    if (!references.includes(reference)) references.push(reference)
  }
  return { references, created }
}

export function dataRows(
  data: AgentData,
  definition: Definition | null | undefined,
  choices: DataSourceChoices | undefined,
): DataRow[] {
  const tableNames = new Map((choices?.tables.items ?? []).map((item) => [item.id, item.name]))
  const collectionNames = new Map(
    (choices?.collections.items ?? []).map((item) => [item.id, item.name]),
  )
  return [
    ...data.tables.map((id): DataRow => {
      const name = tableNames.get(id)
      return {
        kind: 'table',
        value: id,
        title: name ?? id,
        sub: name && name !== id ? `Table · ${id}` : 'Table',
      }
    }),
    ...data.collections.map((reference): DataRow => {
      const bound = boundCollection(definition, reference)
      const name = bound ? collectionNames.get(bound.id) : undefined
      return {
        kind: 'collection',
        value: reference,
        title: name ?? (bound ? humanize(bound.binding) : reference),
        sub: bound ? 'Collection' : 'Not a collection binding of this workflow',
      }
    }),
  ]
}

export function countInput(text: string): number | null | 'invalid' {
  const plain = text.replace(/[\s,.'’]/g, '')
  if (plain === '') return null
  if (!/^\d+$/.test(plain)) return 'invalid'
  const value = Number(plain)
  return Number.isSafeInteger(value) && value >= 1 ? value : 'invalid'
}

export function tableItem(table: {
  id: string
  name: string
  display_name?: string | null
  description?: string | null
}): PickerItem {
  const named = table.name || table.id
  const name = table.display_name || named
  const words = [table.description, name !== table.id ? table.id : null].filter(Boolean)
  return {
    id: table.id,
    kind: 'table',
    name,
    meta:
      name !== named ? (table.description ?? table.id) : name !== table.id ? table.id : undefined,
    keywords: words.length > 0 ? words.join(' ') : undefined,
  }
}

async function catalogTables(api: ApiClient): Promise<CatalogChoices> {
  const body = await unwrap(api.GET('/api/catalog/tables'))
  return {
    items: body.tables.map(tableItem),
    queryNames: new Map(body.tables.map((table) => [table.id, table.query_name || table.id])),
  }
}

function stateOf(query: { isPending: boolean; isError: boolean }): ChoiceState {
  if (query.isError) return 'failed'
  return query.isPending ? 'loading' : 'ready'
}

export function useAgentDataChoices(api: ApiClient, enabled: boolean): DataSourceChoices {
  const tables = useQuery({
    queryKey: TABLES_KEY,
    queryFn: () => catalogTables(api),
    enabled,
    staleTime: 60_000,
    retry: false,
  })
  const collections = useQuery({
    queryKey: COLLECTIONS_KEY,
    queryFn: () => collectionItems(api),
    enabled,
    staleTime: 60_000,
    retry: false,
  })
  const { refetch: refetchTables } = tables
  const { refetch: refetchCollections } = collections
  const tablesState = stateOf(tables)
  const collectionsState = stateOf(collections)
  return useMemo(
    () => ({
      tables: { state: tablesState, items: tables.data?.items ?? [] },
      collections: { state: collectionsState, items: collections.data ?? [] },
      queryNames: tables.data?.queryNames ?? NO_NAMES,
      retry: () => {
        if (tablesState === 'failed') void refetchTables()
        if (collectionsState === 'failed') void refetchCollections()
      },
    }),
    [
      tablesState,
      collectionsState,
      tables.data,
      collections.data,
      refetchTables,
      refetchCollections,
    ],
  )
}

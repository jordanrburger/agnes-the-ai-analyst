import type { RowValues } from '../../patterns'
import type {
  CreateToolRequest,
  MCPMaterializeResult,
  MCPToolProposal,
  MCPToolSummary,
  UpdateToolRequest,
} from './types'
import { pluralize } from '../../patterns/pluralize'

export type ToolMode = 'materialize' | 'passthrough' | 'skip'

export const SAFE_TABLE_NAME = /^[A-Za-z_][A-Za-z0-9_]{0,63}$/

export function suggestExposedName(originalName: string, sourceName: string | null | undefined) {
  const slug = (sourceName || 'src')
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '_')
    .replace(/^_|_$/g, '')
  return `${slug}_${originalName}`
    .replace(/[^A-Za-z0-9_]/g, '_')
    .replace(/^(\d)/, 't_$1')
    .slice(0, 64)
}

export function registeredFor(
  proposal: MCPToolProposal,
  registered: readonly MCPToolSummary[],
): MCPToolSummary | undefined {
  return registered.find((tool) => tool.original_name === proposal.name)
}

export function initialValues(
  proposal: MCPToolProposal,
  registered: readonly MCPToolSummary[],
  sourceName: string | null | undefined,
): RowValues {
  const row = registeredFor(proposal, registered)
  const suggested =
    proposal.suggested_mode === 'materialize' || proposal.suggested_mode === 'skip'
      ? proposal.suggested_mode
      : 'passthrough'
  return {
    mode: row ? 'skip' : suggested,
    exposed_name: row?.exposed_name ?? suggestExposedName(proposal.name, sourceName),
    schedule: '',
  }
}

export function exposedNameOf(values: RowValues, proposal: MCPToolProposal): string {
  return (values.exposed_name ?? '').trim() || proposal.name
}

export function validateSchedule(value: string, values: RowValues): string | undefined {
  if (values.mode === 'materialize' && !value.trim()) {
    return 'Schedule is required for materialize mode.'
  }
  return undefined
}

export function validateExposedName(
  proposals: readonly MCPToolProposal[],
  registered: readonly MCPToolSummary[],
  values: RowValues,
  all: readonly RowValues[],
): string | undefined {
  const index = all.indexOf(values)
  const proposal = proposals[index]
  if (!proposal || values.mode === 'skip') return undefined
  const name = exposedNameOf(values, proposal)
  if (values.mode === 'materialize' && !SAFE_TABLE_NAME.test(name)) {
    return 'A materialized tool becomes a table: use ASCII letters, digits and underscores, not starting with a digit, at most 64 characters.'
  }
  const heldByRegistered = registered.some(
    (tool) => tool.exposed_name === name && tool.original_name !== proposal.name,
  )
  const heldBySelection = all.some(
    (other, i) =>
      i !== index &&
      other.mode !== 'skip' &&
      proposals[i] !== undefined &&
      proposals[i].name !== proposal.name &&
      exposedNameOf(other, proposals[i]) === name,
  )
  if (heldByRegistered || heldBySelection) {
    return 'Two tools would share one exposed name — rename one of them.'
  }
  return undefined
}

export interface ToolSelection {
  proposal: MCPToolProposal
  mode: Exclude<ToolMode, 'skip'>
  exposedName: string
  schedule: string | null
}

export function toSelection(proposal: MCPToolProposal, values: RowValues): ToolSelection | null {
  const mode = values.mode
  if (mode !== 'materialize' && mode !== 'passthrough') return null
  return {
    proposal,
    mode,
    exposedName: exposedNameOf(values, proposal),
    schedule: mode === 'materialize' ? (values.schedule ?? '').trim() || null : null,
  }
}

function isMutating(proposal: MCPToolProposal): boolean {
  const writeNamed =
    proposal.suggested_mode === 'skip' && String(proposal.reason ?? '').includes('mutating')
  return writeNamed || proposal.read_only !== true
}

export type ToolRequest =
  | { kind: 'update'; toolId: string; body: UpdateToolRequest; tightens: boolean }
  | { kind: 'create'; body: CreateToolRequest }

export function toolRequest(
  sourceId: string,
  selection: ToolSelection,
  registered: readonly MCPToolSummary[],
): ToolRequest {
  const { proposal } = selection
  const existing = registeredFor(proposal, registered)
  if (existing) {
    const declaredWrite = proposal.read_only === false
    const body: UpdateToolRequest = {
      exposed_name: selection.exposedName,
      mode: selection.mode,
      schedule: selection.schedule,
      ...(proposal.description != null ? { description: proposal.description } : {}),
      ...(proposal.input_schema != null ? { input_schema: proposal.input_schema } : {}),
      ...(declaredWrite ? { mutating: true } : {}),
    }
    return {
      kind: 'update',
      toolId: existing.tool_id,
      body,
      tightens: declaredWrite && selection.mode === 'passthrough' && !existing.mutating,
    }
  }
  return {
    kind: 'create',
    body: {
      tool_id: `${sourceId}__${proposal.name}`,
      source_id: sourceId,
      original_name: proposal.name,
      exposed_name: selection.exposedName,
      mode: selection.mode,
      description: proposal.description ?? null,
      input_schema: proposal.input_schema ?? null,
      schedule: selection.schedule,
      enabled: true,
      mutating: isMutating(proposal),
    },
  }
}

export interface SaveOutcome {
  saved: number
  createdMutating: number
  tightened: number
  failures: { row: string; detail: string }[]
}

export function saveSummary(outcome: SaveOutcome): { ok: boolean; message: string } {
  const notes: string[] = []
  if (outcome.createdMutating) {
    notes.push(
      `${outcome.createdMutating} new passthrough tool(s) are registered as mutating (the upstream did not declare them read-only, or their names look like writes): a group can call them only through a tool grant with allow_mutating.`,
    )
  }
  if (outcome.tightened) {
    notes.push(
      `${outcome.tightened} existing tool(s) are now mutating because the upstream declares a write.`,
    )
  }
  const note = notes.length ? ` ${notes.join(' ')}` : ''
  if (!outcome.failures.length)
    return { ok: true, message: `Saved ${outcome.saved} tool(s).${note}` }
  const head = pluralize(outcome.failures.length, 'tool failed:', 'tools failed:')
  const summary = outcome.failures.map((f) => `${f.row} — ${f.detail}`).join('; ')
  return { ok: false, message: `${head} ${summary}.${note}` }
}

export function materializeMessage(result: MCPMaterializeResult): {
  ok: boolean
  message: string
} {
  const error = result.errors[0]
  if (error) {
    return {
      ok: false,
      message:
        error.code === 'empty_upstream'
          ? `${error.tool}: upstream returned no rows and there is no previous snapshot — nothing materialized`
          : `Materialize failed: ${error.error}`,
    }
  }
  const table = result.tables[0]
  if (!table) return { ok: true, message: 'Materialize triggered' }
  return {
    ok: true,
    message: table.empty_upstream
      ? `${table.table}: upstream returned no rows — table reset to 0 rows`
      : `${table.table}: ${table.rows} rows materialized`,
  }
}

import type { SourceSummary, ToolSummary } from './api'

const WRITE_VERB =
  /^(create|delete|remove|drop|deploy|modify|update|patch|set|add|put|post|write|rename|move|copy|start|stop|restart|enable|disable|install|uninstall|run|execute|trigger|publish|unpublish|share|revoke|grant|import|upload)(_|$)/
const READ_VERB = /^(get|list|read|search|fetch|describe|show|find|query)(_|$)/

export interface ListerTool {
  id: string
  name: string
}

export interface Server {
  id: string
  name: string
  url: string
  listerToolId: string | null
  listerCandidates: ListerTool[]
  listerSwitchedOff: boolean
}

function toolName(tool: ToolSummary) {
  return tool.original_name || tool.exposed_name || ''
}

function requiredInputs(tool: ToolSummary) {
  const schema = tool.input_schema as { required?: unknown } | null | undefined
  return Array.isArray(schema?.required) ? schema.required.length : 0
}

function rank(tool: ToolSummary) {
  const name = toolName(tool).toLowerCase()
  const read = READ_VERB.test(name)
  if (read && tool.mutating === false) return 0
  if (read) return 1
  if (tool.mutating === false) return 2
  return 3
}

export function listerCandidates(tools: ToolSummary[], ignoreEnabled = false): ListerTool[] {
  return tools
    .map((tool, index) => ({ tool, index }))
    .filter(({ tool }) => {
      const name = toolName(tool).toLowerCase()
      if (!name.includes('data') || !name.includes('app')) return false
      if (!ignoreEnabled && tool.enabled === false) return false
      if (WRITE_VERB.test(name)) return false
      return requiredInputs(tool) === 0
    })
    .sort((a, b) => rank(a.tool) - rank(b.tool) || a.index - b.index)
    .map(({ tool }) => ({ id: tool.tool_id, name: toolName(tool) }))
}

export function toServer(summary: SourceSummary, tools: ToolSummary[]): Server {
  const candidates = listerCandidates(tools)
  return {
    id: summary.id,
    name: summary.name || summary.id,
    url: summary.url || summary.command || '',
    listerToolId: candidates[0]?.id ?? null,
    listerCandidates: candidates,
    listerSwitchedOff: candidates.length === 0 && listerCandidates(tools, true).length > 0,
  }
}

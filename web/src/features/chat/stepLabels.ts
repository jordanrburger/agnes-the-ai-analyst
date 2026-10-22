import type { JsonValue } from '../../api/chatFrames'

const TOOL_LABELS: Readonly<Record<string, string>> = {
  Bash: 'Running a command',
  Read: 'Reading a file',
  Write: 'Writing a file',
  Edit: 'Editing a file',
  Glob: 'Listing files',
  remember: 'Proposing a note',
  Grep: 'Searching files',
  Task: 'Delegating to a subagent',
  Agent: 'Delegating to a subagent',
  WebSearch: 'Searching the web',
  WebFetch: 'Fetching a page',
  TodoWrite: 'Planning steps',
  EnterPlanMode: 'Entering plan mode',
  ExitPlanMode: 'Presenting a plan',
  graph_search: 'Searched the knowledge graph',
  graph_neighbors: 'Walked related nodes',
  graph_edges: 'Listed relationships',
  graph_claims: 'Read the evidence',
  fact_search: 'Searched the knowledge graph',
  fact_neighbors: 'Walked related nodes',
  fact_edges: 'Listed relationships',
  fact_claims: 'Read the evidence',
  delegate_to_agent: 'Delegating to another agent',
  wallet_discover: 'Search paid services (x402 catalog)',
  wallet_paid_fetch: 'Buy with company wallet',
  paid_fetch: 'Buy with company wallet',
  wallet_status: 'Check my spending budget',
}

const BASH_COMMAND_LABELS: readonly (readonly [string, string])[] = [
  ['agnes catalog', 'Reading the data catalog'],
  ['agnes schema', 'Reading a table schema'],
  ['agnes describe', 'Sampling table rows'],
  ['agnes query', 'Querying data'],
  ['agnes snapshot', 'Snapshotting remote data'],
  ['agnes stack', 'Browsing data packages'],
  ['agnes pull', 'Syncing data'],
  ['python', 'Running Python'],
]

const STEP_PAST: Readonly<Record<string, string>> = {
  Reading: 'Read',
  Running: 'Ran',
  Writing: 'Wrote',
  Editing: 'Edited',
  Listing: 'Listed',
  Proposing: 'Proposed',
  Searching: 'Searched',
  Delegating: 'Delegated',
  Fetching: 'Fetched',
  Planning: 'Planned',
  Entering: 'Entered',
  Presenting: 'Presented',
  Querying: 'Queried',
  Sampling: 'Sampled',
  Snapshotting: 'Snapshotted',
  Browsing: 'Browsed',
  Syncing: 'Synced',
  Checking: 'Checked',
  Creating: 'Created',
  Publishing: 'Published',
}

const STEP_LABELS: Readonly<Record<string, readonly [string, string]>> = {
  query: ['Querying data', 'Queried data'],
  catalog: ['Reading the data catalog', 'Read the data catalog'],
  schema: ['Reading a table schema', 'Read a table schema'],
  describe: ['Sampling table rows', 'Sampled table rows'],
  get_schema: ['Reading a table schema', 'Read a table schema'],
  artifact_create: ['Creating an artifact', 'Created an artifact'],
  artifact_update: ['Publishing a new version', 'Published a new version'],
  artifact_get: ['Reading an artifact', 'Read an artifact'],
  artifact_read: ['Reading an artifact', 'Read an artifact'],
  artifact_list: ['Listing artifacts', 'Listed artifacts'],
  glossary_get: ['Reading a glossary term', 'Read a glossary term'],
  get_semantic_context: ['Reading metric definitions', 'Read metric definitions'],
  metrics_list: ['Listing metrics', 'Listed metrics'],
  metric_get: ['Reading a metric definition', 'Read a metric definition'],
  knowledge_search: ['Searching your knowledge', 'Searched your knowledge'],
  collections_search: ['Searching your documents', 'Searched your documents'],
  crm_search_accounts: ['Searching CRM accounts', 'Searched CRM accounts'],
  crm_search_opportunities: ['Searching CRM opportunities', 'Searched CRM opportunities'],
  crm_pipeline: ['Reading the sales pipeline', 'Read the sales pipeline'],
}

const CHAINED = /&&|\|\||[;|]/

export const plainToolName = (tool: string) => /^mcp__.+?__(.+)$/.exec(tool)?.[1] ?? tool

const stringArg = (args: Record<string, JsonValue>, key: string) => {
  const value = args[key]
  return typeof value === 'string' ? value : ''
}

const queriedTable = (bare: string, args: Record<string, JsonValue>) => {
  const command = stringArg(args, 'command')
  const sql =
    bare === 'query'
      ? stringArg(args, 'sql')
      : bare === 'Bash' &&
          /^\s*agnes query\b/.test(command) &&
          !CHAINED.test(command.replace(/'[^']*'|"(?:\\.|[^"\\])*"/g, ''))
        ? command
        : ''
  const match = /\bfrom\s+([A-Za-z0-9_."]+)/i.exec(sql)
  const name = match?.[1]?.replace(/"/g, '').split('.').pop() ?? ''
  return name.length <= 60 ? name : ''
}

export const toolLabel = (tool: string, args: Record<string, JsonValue>) => {
  const bare = plainToolName(tool)
  if (bare === 'Bash') {
    const command = stringArg(args, 'command').trim()
    return (
      BASH_COMMAND_LABELS.find(([prefix]) => command.startsWith(prefix))?.[1] ?? 'Running a command'
    )
  }
  const known = TOOL_LABELS[bare]
  if (known) return known
  const words = bare.replace(/[_-]+/g, ' ').trim()
  return words ? words.charAt(0).toUpperCase() + words.slice(1) : 'tool'
}

export interface StepLabels {
  present: string
  past: string
  href?: string
}

const DEFINITION_LOOKUPS: Readonly<Record<string, StepLabels>> = {
  glossary_search: {
    present: "Checked your organization's glossary",
    past: "Checked your organization's glossary",
    href: '/semantic-layer?tab=all_glossary',
  },
}

const bareName = (tool: string) => tool.split('__').pop() ?? tool

export const stepLabels = (tool: string, args: Record<string, JsonValue>): StepLabels => {
  const definition = DEFINITION_LOOKUPS[bareName(tool)]
  if (definition) return definition
  const bare = plainToolName(tool)
  const table = queriedTable(bare, args)
  if (table) return { present: `Querying ${table}`, past: `Queried ${table}` }
  const fixed = STEP_LABELS[bare]
  if (fixed) return { present: fixed[0], past: fixed[1] }
  if (bare === 'Bash' && CHAINED.test(stringArg(args, 'command'))) {
    return { present: 'Running a command', past: 'Ran a command' }
  }
  const label = toolLabel(tool, args)
  const match = /^(\S+)(.*)$/.exec(label)
  const verb = match?.[1] ? STEP_PAST[match[1]] : undefined
  if (verb && match) return { present: label, past: verb + (match[2] ?? '') }
  if (TOOL_LABELS[bare]) return { present: label, past: label }
  return { present: `Using ${label}`, past: `Used ${label}` }
}

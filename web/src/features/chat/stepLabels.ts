import type { JsonValue } from '../../api/chatFrames'
import { writtenStatus } from './textingStyle'
import { currentBrand } from '../../brand'

const TOOL_LABELS: Readonly<Record<string, string>> = {
  Bash: 'Running a command',
  Read: 'Reading a file',
  Write: 'Writing a file',
  Edit: 'Editing a file',
  Glob: 'Listing files',
  remember: 'Proposing a note',
  Grep: 'Searching files',
  Task: 'Handing part of this to a helper',
  Agent: 'Handing part of this to a helper',
  WebSearch: 'Searching the web',
  WebFetch: 'Fetching a page',
  TodoWrite: 'Planning steps',
  EnterPlanMode: 'Planning the approach',
  ExitPlanMode: 'Presenting a plan',
  graph_search: 'Looking through company knowledge',
  graph_neighbors: 'Following related topics',
  graph_edges: 'Following related topics',
  graph_claims: 'Reading the evidence',
  fact_search: 'Looking through company knowledge',
  fact_neighbors: 'Following related topics',
  fact_edges: 'Following related topics',
  fact_claims: 'Reading the evidence',
}

const BASH_COMMAND_LABELS: readonly (readonly [string, string])[] = [
  ['agnes catalog', 'Checking which data is available'],
  ['agnes schema', "Checking a table's columns"],
  ['agnes describe', 'Looking at sample rows'],
  ['agnes query', 'Looking up data'],
  ['agnes snapshot', 'Copying a slice of the data'],
  ['agnes stack', 'Browsing data packages'],
  ['agnes pull', 'Syncing data'],
  ['python', 'Running a calculation'],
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
  Copying: 'Copied',
  Handing: 'Handed',
  Asking: 'Asked',
  Buying: 'Bought',
  Browsing: 'Browsed',
  Syncing: 'Synced',
  Checking: 'Checked',
  Creating: 'Created',
  Publishing: 'Published',
  Looking: 'Looked',
  Following: 'Followed',
  Updating: 'Updated',
  Counting: 'Counted',
}

const STEP_LABELS: Readonly<Record<string, readonly [string, string]>> = {
  query: ['Looking up data', 'Looked up data'],
  catalog: ['Checking which data is available', 'Checked which data is available'],
  schema: ["Checking a table's columns", "Checked a table's columns"],
  describe: ['Looking at sample rows', 'Looked at sample rows'],
  get_schema: ["Checking a table's columns", "Checked a table's columns"],
  whoami: ['Checking your profile', 'Checked your profile'],
  get_me: ['Checking your profile', 'Checked your profile'],
  wallet_discover: ['Looking for paid services', 'Looked for paid services'],
  wallet_paid_fetch: ['Buying with the company wallet', 'Bought with the company wallet'],
  paid_fetch: ['Buying with the company wallet', 'Bought with the company wallet'],
  wallet_status: ['Checking the spending budget', 'Checked the spending budget'],
  get_semantic_schema: ['Reading how the data is modeled', 'Read how the data is modeled'],
  validate_semantic_query: [
    'Checking the query against definitions',
    'Checked the query against definitions',
  ],
  certified_query_get: ['Reading a certified query', 'Read a certified query'],
  certified_query_run: ['Running a certified query', 'Ran a certified query'],
  certified_queries_list: ['Listing certified queries', 'Listed certified queries'],
  artifact_query: ['Reading data from an artifact', 'Read data from an artifact'],
  artifact_share: ['Sharing an artifact', 'Shared an artifact'],
  library_list: ['Browsing the Library', 'Browsed the Library'],
  library_show: ['Opening a Library item', 'Opened a Library item'],
  skills: ['Checking available skills', 'Checked available skills'],
  chat_skills: ['Checking available skills', 'Checked available skills'],
  skill_read: ['Reading a skill', 'Read a skill'],
  monitoring_brief: ['Checking what changed', 'Checked what changed'],
  monitoring_findings: ['Checking what changed', 'Checked what changed'],
  crm_forecast: ['Reading the CRM forecast', 'Read the CRM forecast'],
  crm_pipeline_summary: ['Reading the sales pipeline', 'Read the sales pipeline'],
  agent_ask: ['Asking another agent', 'Asked another agent'],
  message_agent: ['Messaging another agent', 'Messaged another agent'],
  report_cant_answer: ['Noting a gap in the data', 'Noted a gap in the data'],
  flag_semantic_issue: ['Flagging a definition problem', 'Flagged a definition problem'],
  effective_access: ['Checking who can see this', 'Checked who can see this'],
  data_app_deploy: ['Publishing a data app', 'Published a data app'],
  workflow_run: ['Starting a workflow', 'Started a workflow'],
  workflow_show: ['Reading the workflow', 'Read the workflow'],
  workflow_dsl: ['Reading the workflow language', 'Read the workflow language'],
  workflow_edit_preview: ['Checking the change', 'Checked the change'],
  workflow_validate: ['Checking the workflow', 'Checked the workflow'],
  workflow_update: ['Saving a new version', 'Saved a new version'],
  workflow_readiness: ['Checking what blocks activation', 'Checked what blocks activation'],
  workflow_run_show: ['Reading the run', 'Read the run'],
  workflow_runs: ['Reading recent runs', 'Read recent runs'],
  workflow_template_get: ['Reading a template', 'Read a template'],
  tool_docs: ['Reading how a tool works', 'Read how a tool works'],
  ToolSearch: ['Getting tools ready', 'Got tools ready'],
  search: ['Searching', 'Searched'],
  fetch: ['Opening a page', 'Opened a page'],
  artifact_create: ['Creating an artifact', 'Created an artifact'],
  artifact_update: ['Publishing a new version', 'Published a new version'],
  artifact_get: ['Reading an artifact', 'Read an artifact'],
  artifact_read: ['Reading an artifact', 'Read an artifact'],
  artifact_list: ['Listing artifacts', 'Listed artifacts'],
  glossary_get: ['Reading a glossary term', 'Read a glossary term'],
  get_semantic_context: ['Reading metric definitions', 'Read metric definitions'],
  metrics_list: ['Listing metrics', 'Listed metrics'],
  metric_get: ['Reading a metric definition', 'Read a metric definition'],
  knowledge_search: ["Searching your team's knowledge", "Searched your team's knowledge"],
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

const TRAILING_VIEW = /\s*\|\s*(head|tail|jq|wc|cat|less|column)\b[^|&;]*$/

const commandOf = (args: Record<string, JsonValue>) =>
  stringArg(args, 'command').replace(TRAILING_VIEW, '')

const queriedTable = (bare: string, args: Record<string, JsonValue>) => {
  const command = commandOf(args)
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

const tableWords = (table: string) =>
  table
    .replace(/^(f|d|fct|dim|stg|raw|vw|v)_/i, '')
    .split(/[_-]+/)
    .filter(Boolean)
    .map((word) => PROPER_WORDS[word.toLowerCase()] ?? word)
    .join(' ') || table

const TOOL_VERBS: Readonly<Record<string, readonly [string, string]>> = {
  search: ['Searching', 'Searched'],
  find: ['Searching', 'Searched'],
  list: ['Listing', 'Listed'],
  get: ['Reading', 'Read'],
  read: ['Reading', 'Read'],
  fetch: ['Reading', 'Read'],
  query: ['Looking up', 'Looked up'],
  create: ['Creating', 'Created'],
  update: ['Updating', 'Updated'],
  delete: ['Deleting', 'Deleted'],
  remove: ['Removing', 'Removed'],
  save: ['Saving', 'Saved'],
  send: ['Sending', 'Sent'],
  post: ['Posting', 'Posted'],
  count: ['Counting', 'Counted'],
}

const PROPER_WORDS: Readonly<Record<string, string>> = {
  linear: 'Linear',
  slack: 'Slack',
  github: 'GitHub',
  gh: 'GitHub',
  jira: 'Jira',
  crm: 'CRM',
  notion: 'Notion',
  hubspot: 'HubSpot',
  salesforce: 'Salesforce',
  keboola: 'Keboola',
  stripe: 'Stripe',
  gmail: 'Gmail',
  sentry: 'Sentry',
  amplitude: 'Amplitude',
  fx: 'FX',
  aws: 'AWS',
  gcp: 'GCP',
  sow: 'SOW',
  ec2: 'EC2',
  bq: 'BigQuery',
  kpi: 'KPI',
  mrr: 'MRR',
  arr: 'ARR',
  api: 'API',
  sql: 'SQL',
  id: 'ID',
}

const SUBJECT_WORDS: Readonly<Record<string, string>> = { me: 'your profile', my: 'your' }

const verbIndex = (words: readonly string[]) => {
  const last = words.length - 1
  if (last > 0 && words[last] !== 'query' && TOOL_VERBS[words[last] ?? '']) return last
  return words.findIndex((word, at) => TOOL_VERBS[word] && (word !== 'query' || at === 0))
}

const verbLabels = (bare: string): StepLabels | null => {
  const words = bare
    .replace(/([a-z])([A-Z])/g, '$1_$2')
    .toLowerCase()
    .split(/[_\s-]+/)
    .filter(Boolean)
  if (words.length > 4 || words.some((word) => /\d/.test(word))) return null
  const index = verbIndex(words)
  const verb = index === -1 ? undefined : TOOL_VERBS[words[index] ?? '']
  if (!verb) return null
  const rest = words
    .filter((_, at) => at !== index)
    .map((word) => PROPER_WORDS[word] ?? SUBJECT_WORDS[word] ?? word)
    .join(' ')
  if (!rest) return null
  return { present: `${verb[0]} ${rest}`, past: `${verb[1]} ${rest}` }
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
  const words = bare
    .split(/[_-]+/)
    .filter(Boolean)
    .map((word) => PROPER_WORDS[word.toLowerCase()] ?? word)
    .join(' ')
  return words ? words.charAt(0).toUpperCase() + words.slice(1) : 'tool'
}

export interface StepLabels {
  present: string
  past: string
  href?: string
}

const DEFINITION_LOOKUPS: Readonly<Record<string, StepLabels>> = {
  glossary_search: {
    present: "Checking your organization's glossary",
    past: "Checked your organization's glossary",
    href: '/semantic-layer?tab=all_glossary',
  },
}

const bareName = (tool: string) => tool.split('__').pop() ?? tool

export const stepLabels = (tool: string, args: Record<string, JsonValue>): StepLabels => {
  const definition = DEFINITION_LOOKUPS[bareName(tool)]
  if (definition) return definition
  const settled = settledLabels(tool, args)
  const written = DESCRIBED_TOOLS.has(plainToolName(tool)) ? writtenStatus(args['description']) : ''
  return written ? { ...settled, present: written } : settled
}

const DESCRIBED_TOOLS: ReadonlySet<string> = new Set(['Bash', 'Task', 'Agent'])

const settledLabels = (tool: string, args: Record<string, JsonValue>): StepLabels => {
  const bare = plainToolName(tool)
  const table = queriedTable(bare, args)
  if (table) {
    const subject = tableWords(table)
    return { present: `Looking up ${subject}`, past: `Looked up ${subject}` }
  }
  if (bare === 'message_agent') {
    const to = typeof args['to'] === 'string' ? args['to'].trim() : ''
    if (to) return { present: `Messaging ${to}`, past: `Messaged ${to}` }
  }
  if (bare === 'server_info') {
    const brand = currentBrand().full
    return { present: `Checking that ${brand} is ready`, past: `Checked that ${brand} is ready` }
  }
  const fixed = STEP_LABELS[bare]
  if (fixed) return { present: fixed[0], past: fixed[1] }
  if (bare === 'Bash' && CHAINED.test(commandOf(args))) {
    return { present: 'Running a command', past: 'Ran a command' }
  }
  const label = toolLabel(tool, args)
  const match = /^(\S+)(.*)$/.exec(label)
  const verb = match?.[1] ? STEP_PAST[match[1]] : undefined
  if (verb && match) return { present: label, past: verb + (match[2] ?? '') }
  if (TOOL_LABELS[bare]) return { present: label, past: label }
  return verbLabels(bare) ?? { present: `Using ${label}`, past: `Used ${label}` }
}

export const readableName = (raw: string): string => {
  const words = raw
    .split(/[_\s-]+/)
    .filter(Boolean)
    .map((word) => PROPER_WORDS[word.toLowerCase()] ?? word.toLowerCase())
    .join(' ')
  return words ? words.charAt(0).toUpperCase() + words.slice(1) : raw
}

const VERBISH: ReadonlySet<string> = new Set([
  'mark',
  'set',
  'toggle',
  'enable',
  'disable',
  'run',
  'start',
  'stop',
  'reset',
  'sync',
  'add',
])

const VAGUE_SUBJECTS: ReadonlySet<string> = new Set(['web', 'data', 'it', 'all', 'item', 'items'])

const DESTRUCTIVE_VERBS: ReadonlySet<string> = new Set([
  'delete',
  'remove',
  'purge',
  'drop',
  'trash',
  'unset',
  'revoke',
])

const withArticle = (phrase: string) => {
  const last = phrase.split(' ').at(-1) ?? ''
  if (last.endsWith('s')) return phrase
  return `${/^[aeiou]/i.test(phrase) ? 'an' : 'a'} ${phrase}`
}

const toolWords = (tool: string) =>
  plainToolName(tool)
    .replace(/([a-z])([A-Z])/g, '$1_$2')
    .toLowerCase()
    .split(/[_\s-]+/)
    .filter(Boolean)

export const isDestructiveTool = (tool: string) =>
  toolWords(tool).some((word) => DESTRUCTIVE_VERBS.has(word))

export const actionPhrase = (tool: string): string | null => {
  const words = toolWords(tool)
  if (words.length > 4 || words.some((word) => /\d/.test(word))) return null
  const index = verbIndex(words)
  const verb = index === -1 ? undefined : words[index]
  if (!verb) return null
  const others = words.filter((_, at) => at !== index)
  if (others.length === 0 || others.some((word) => VERBISH.has(word) || word === 'draft'))
    return null
  if (others.slice(1).some((word) => SUBJECT_WORDS[word])) return null
  if (others.length === 1 && VAGUE_SUBJECTS.has(others[0] ?? '')) return null
  const rest = others.map((word) => PROPER_WORDS[word] ?? SUBJECT_WORDS[word] ?? word).join(' ')
  const base = verb === 'get' || verb === 'fetch' ? 'read' : verb === 'query' ? 'look up' : verb
  if (verb === 'remove' && others.length === 1) return `remove an item from the ${rest}`
  return `${base} ${withArticle(rest)}`
}

import { AgnesIcon, type AgnesIconName } from './icons/AgnesIcon'
import { KindGlyph } from './KindGlyph'

export type StepKind =
  | 'data'
  | 'definitions'
  | 'knowledge'
  | 'documents'
  | 'memory'
  | 'files'
  | 'artifacts'
  | 'apps'
  | 'agents'
  | 'skills'
  | 'wallet'
  | 'code'
  | 'web'
  | 'plan'
  | 'connection'

const BY_TOOL: Readonly<Record<string, StepKind>> = {
  query: 'data',
  catalog: 'data',
  schema: 'data',
  get_schema: 'data',
  describe: 'data',
  glossary_search: 'definitions',
  glossary_get: 'definitions',
  get_semantic_context: 'definitions',
  get_semantic_schema: 'definitions',
  validate_semantic_query: 'definitions',
  metrics_list: 'definitions',
  metric_get: 'definitions',
  knowledge_search: 'knowledge',
  collections_search: 'documents',
  collections_list: 'documents',
  collection_get: 'documents',
  collection_file_read: 'documents',
  remember: 'memory',
  Read: 'files',
  Write: 'files',
  Edit: 'files',
  MultiEdit: 'files',
  NotebookEdit: 'files',
  Glob: 'files',
  Grep: 'files',
  LS: 'files',
  Task: 'agents',
  Agent: 'agents',
  delegate_to_agent: 'agents',
  Skill: 'skills',
  paid_fetch: 'wallet',
  WebSearch: 'web',
  WebFetch: 'web',
  TodoWrite: 'plan',
  EnterPlanMode: 'plan',
  ExitPlanMode: 'plan',
}

const BY_PREFIX: readonly (readonly [string, StepKind])[] = [
  ['graph_', 'knowledge'],
  ['fact_', 'knowledge'],
  ['semantic_', 'definitions'],
  ['artifact_', 'artifacts'],
  ['data_app_', 'apps'],
  ['agnes_data_app_', 'apps'],
  ['agent_', 'agents'],
  ['wallet_', 'wallet'],
]

const AGNES_DATA_COMMAND = /^\s*agnes\s+(catalog|schema|describe|query|snapshot|stack|pull)\b/

const CHAINED = /&&|\|\||[;|]/

const AGNES_SERVERS = new Set([
  'agnes',
  'agnes-wallet',
  'agnes-foundation',
  'agnes-delegation',
  'host',
])

const isDataCommand = (command: string) =>
  AGNES_DATA_COMMAND.test(command) &&
  !CHAINED.test(command.replace(/'[^']*'|"(?:\\.|[^"\\])*"/g, ''))

export function stepKind(tool: string, command = ''): StepKind {
  const mcp = /^mcp__(.+?)__(.+)$/.exec(tool)
  if (mcp && !AGNES_SERVERS.has(mcp[1] ?? '')) return 'connection'
  const bare = mcp?.[2] ?? tool
  if (bare === 'Bash') return isDataCommand(command) ? 'data' : 'code'
  const known = BY_TOOL[bare]
  if (known) return known
  return BY_PREFIX.find(([prefix]) => bare.startsWith(prefix))?.[1] ?? 'connection'
}

const AGNES: Partial<Record<StepKind, AgnesIconName>> = {
  data: 'data',
  knowledge: 'library',
  documents: 'folder',
  memory: 'memory',
  files: 'file',
  artifacts: 'artifacts',
  apps: 'app',
  agents: 'agents',
  skills: 'skill',
  wallet: 'wallet',
  code: 'terminal',
  web: 'web',
  plan: 'plan',
  connection: 'connection',
}

export function StepKindIcon({ kind }: { kind: StepKind }) {
  if (kind === 'definitions') return <KindGlyph kind="definitions" />
  return <AgnesIcon name={AGNES[kind] ?? 'connection'} />
}

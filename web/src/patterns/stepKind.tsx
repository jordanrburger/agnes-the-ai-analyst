import { TriangleAlert } from '@keboola/design/icons'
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
  effective_access: 'data',
  apply_semantic_model: 'definitions',
  flag_semantic_issue: 'definitions',
  mute_semantic_check: 'definitions',
  unmute_semantic_check: 'definitions',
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
  remember_standing_instruction: 'memory',
  chat_upload_file: 'files',
  chat_skills: 'skills',
  skills: 'skills',
  skill_read: 'skills',
  connections_list: 'connection',
  connection_offer: 'connection',
  my_secret_test: 'connection',
  source_credentials_status: 'connection',
  contribute_skill: 'skills',
  list_contributed_skills: 'skills',
  delete_contributed_skill: 'skills',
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
  ['knowledge_', 'knowledge'],
  ['shared_knowledge_', 'knowledge'],
  ['library_', 'knowledge'],
  ['documentation_', 'knowledge'],
  ['semantic_', 'definitions'],
  ['glossary_', 'definitions'],
  ['metric_', 'definitions'],
  ['metrics_', 'definitions'],
  ['certified_', 'definitions'],
  ['certification_', 'definitions'],
  ['collection_', 'documents'],
  ['collections_', 'documents'],
  ['artifact_', 'artifacts'],
  ['design_system_', 'artifacts'],
  ['content_system_', 'artifacts'],
  ['data_app_', 'apps'],
  ['agnes_data_app_', 'apps'],
  ['agent_', 'agents'],
  ['personal_agent_', 'agents'],
  ['store_', 'skills'],
  ['marketplace_', 'skills'],
  ['stack_', 'data'],
  ['wallet_', 'wallet'],
  ['apify_', 'web'],
]

export const STEP_KINDS: readonly StepKind[] = [
  'data',
  'definitions',
  'knowledge',
  'documents',
  'memory',
  'files',
  'artifacts',
  'apps',
  'agents',
  'skills',
  'wallet',
  'code',
  'web',
  'plan',
  'connection',
]

export const STEP_KIND_LABEL: Readonly<Record<StepKind, string>> = {
  data: 'Data',
  definitions: 'Definitions',
  knowledge: 'Knowledge',
  documents: 'Documents',
  memory: 'Memory',
  files: 'Files',
  artifacts: 'Artifacts',
  apps: 'Apps',
  agents: 'Agents',
  skills: 'Skills',
  wallet: 'Wallet',
  code: 'Code',
  web: 'Web',
  plan: 'Plan',
  connection: 'Connections',
}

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

export function knownStepKind(tool: string, command = ''): StepKind | undefined {
  const mcp = /^mcp__(.+?)__(.+)$/.exec(tool)
  if (mcp && !AGNES_SERVERS.has(mcp[1] ?? '')) return 'connection'
  const bare = mcp?.[2] ?? tool
  if (bare === 'Bash') return isDataCommand(command) ? 'data' : 'code'
  return BY_TOOL[bare] ?? BY_PREFIX.find(([prefix]) => bare.startsWith(prefix))?.[1]
}

export function stepKind(tool: string, command = ''): StepKind {
  return knownStepKind(tool, command) ?? 'connection'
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

export function StepKindIcon({ kind, problem = false }: { kind: StepKind; problem?: boolean }) {
  if (problem) return <TriangleAlert className="chat-step-problem" aria-hidden />
  if (kind === 'definitions') return <KindGlyph kind="definitions" />
  return <AgnesIcon name={AGNES[kind] ?? 'connection'} />
}

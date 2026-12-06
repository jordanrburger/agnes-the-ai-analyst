import type {
  SettingsChange,
  SettingsView,
  SettingValue,
  UploadRule,
} from '../../patterns/settingsParts'
import { currentBrand } from '../../brand'

const text = (v: SettingValue): string => (typeof v === 'string' ? v.trim() : '')
const empty = (v: SettingValue): boolean =>
  v === null || v === '' || (Array.isArray(v) && v.length === 0)

const BUILT_IN_MODEL = 'claude-haiku-5-5'

export const aiAreaAbout = (brandName: string) =>
  `The AI services ${brandName} uses, the models for its own work and for chat, and their keys.`

export const ownWorkModel = (brandName: string) => ({
  label: `Model for ${brandName}’s own work`,
  help: `The model for ${brandName}’s own work: summaries, analysis and checks. Faster models cost less; stronger ones handle harder questions. Chat has its own model, below.`,
})

export const OPTION_LABELS: Record<string, string> = {
  anthropic: 'Anthropic',
  openai_compat: 'OpenAI-compatible gateway',
  vertex: 'Google Vertex AI',
  keboola: 'Keboola',
  bigquery: 'BigQuery',
  local: 'Not set (local files)',
  csv: 'CSV files',
  rail: 'Left column',
  topbar: 'Top bar',
  'base-sepolia': 'Test network, test money (base-sepolia)',
  base: 'Live network, real money (base)',
}

export const DOMAIN = {
  test: (v: string) => /^[a-z0-9-]+(\.[a-z0-9-]+)+$/i.test(v.replace(/^@/, '')),
  example: 'yourcompany.com',
}

const PNG = { 'image/png': ['.png'] }
const SVG = { 'image/svg+xml': ['.svg'] }

export const UPLOADS: Record<string, UploadRule> = {
  'instance.favicon': {
    accept: { ...PNG, 'image/x-icon': ['.ico'], 'image/vnd.microsoft.icon': ['.ico'], ...SVG },
    types: 'PNG, ICO or SVG',
    maxBytes: 50 * 1024,
    store: 'href',
    link: true,
  },
  'instance.logo_mark_svg': {
    accept: { ...PNG, ...SVG },
    types: 'PNG or SVG',
    maxBytes: 100 * 1024,
    store: 'markup',
  },
}

const QUESTIONS: [RegExp, string[]][] = [
  [/\b(who|what)\b.*\b(chang|edit|did)|\b(history|audit|changed)\b/i, ['history']],
  [
    /\b(company|single|work)\b.*\b(login|sign)|\bsso\b|\bentra\b|\bokta\b|\bmicrosoft\b/i,
    ['card:sso-section', 'card:group-sources-section', 'auth.providers'],
  ],
  [
    /\b(cheap|cheaper|faster|smarter|better)\b.*\bmodel\b|\bmodel\b.*\b(cost|price|cheap)/i,
    ['ai.model'],
  ],
  [/\b(file storage|storage|bucket|s3)\b/i, ['card:artifacts-store-credentials-section']],
  [
    /\b(who|which people)\b.*\b(sign|log|access|get in|join)|\bsign.?in\b|\blog.?in\b|\b(our|my) (company|domain|team)\b|\b(only|restrict)\b.*\b(company|domain|people|us)\b/i,
    ['auth.allowed_domain', 'auth.providers'],
  ],
  [
    /\bchat\b.*\b(work|broken|fail|down|off)|\bwhy\b.*\bchat\b/i,
    ['chat.enabled', 'card:chat-section', 'ai.api_key'],
  ],
  [
    /\b(cost|spend|budget|money|expensive)/i,
    [
      'chat.daily_anthropic_spend_usd',
      'data_source.bigquery.bq_max_scan_bytes',
      'chat.rate_messages_per_hour',
    ],
  ],
  [
    /\b(subprocessors?|residency|(another|second|extra|more) (ai |llm )?(providers?|gateways?|compan(y|ies))|(another|second) ai)\b/i,
    ['ai.providers'],
  ],
  [
    /\bchat\b.*\bmodels?\b|\bmodels?\b.*\bchat\b/i,
    ['chat.copilot.conversation.model', 'chat.copilot.choice.models'],
  ],
  [/\b(ai|model|claude|gpt|llm)\b/i, ['ai.provider', 'ai.model', 'ai.api_key']],
  [
    /\b(logo|brand|name|colou?r|theme)\b/i,
    ['instance.name', 'instance.logo_svg', 'instance.theme'],
  ],
  [
    /\b(how long|keep|retention|delete|forget)\b/i,
    ['retention.session_transcripts_days', 'retention.daily_backups_days'],
  ],
  [/\bslack\b/i, ['card:slack-secrets-section']],
  [/\b(email|mail|smtp)\b/i, ['email.from_address']],
  [/\brestart\b/i, ['card:processes-section']],
  [/\b(backup|export|import|copy settings)\b/i, ['transfer']],
  [/\b(data source|keboola|bigquery|warehouse|connect)\b/i, ['data_source.type']],
  [/\bchat\b/i, ['chat.enabled', 'card:chat-section']],
]

export function answers(query: string): string[] {
  const q = query.trim()
  if (q.split(/\s+/).length < 2 && !q.endsWith('?')) return []
  return QUESTIONS.find(([pattern]) => pattern.test(q))?.[1] ?? []
}

export const cardCopy = (brandName: string): Record<string, { title?: string; about: string }> => ({
  'cfg-s-data_source:BigQuery': {
    title: 'BigQuery connection',
    about: `Google Cloud project and service account key, and a test that ${brandName} can read it.`,
  },
  'cfg-s-data_source:Keboola': {
    title: 'Keboola connection',
    about: `Keboola address and storage token, and a test that ${brandName} can read your project.`,
  },
  'cfg-s-data_source:Data source': {
    title: 'Data source keys',
    about: `The keys ${brandName} uses to reach your data source.`,
  },
  'cfg-s-artifacts': {
    title: 'Artifact checks',
    about: 'The AI check on shared artifacts, expiry reminders and usage reporting.',
  },
  'chat-section': {
    title: 'Chat key',
    about:
      'Chat uses its own Anthropic key, separate from the main AI key. Add it and test it here.',
  },
  'slack-secrets-section': { title: 'Slack', about: `Lets people ask ${brandName} from Slack.` },
  'support-secrets-section': {
    title: 'Support mirror',
    about: `Connects ${brandName} to your support desk.`,
  },
  'jira-secrets-section': { title: 'Jira', about: `Keeps Jira issues in ${brandName} up to date.` },
  'artifacts-usage-telemetry-section': {
    title: 'Usage reporting',
    about: 'Sends artifact usage to your own collector.',
  },
  'artifacts-store-credentials-section': {
    title: 'File storage',
    about: `Where ${brandName} keeps artifacts and uploaded files.`,
  },
  'otlp-export-section': {
    title: 'Monitoring',
    about: 'Sends traces to your monitoring tool.',
  },
  'sso-section': {
    title: 'Company single sign-on',
    about: 'Lets people sign in with Microsoft Entra or another company login.',
  },
  'group-sources-section': {
    title: 'Group sync',
    about: 'Brings in groups from Okta so access follows your company directory.',
  },
  'entra-group-source-section': {
    title: 'Entra group sync',
    about:
      'Reads groups from Microsoft Entra in the background so access follows your company directory.',
  },
  'artifact-summaries-section': {
    title: 'Artifact summaries',
    about: 'Writes short summaries for artifacts that have none.',
  },
  'processes-section': {
    title: 'Restart processes',
    about: `See what is running and restart parts of ${brandName}.`,
  },
})

const MODEL_FAMILIES: [RegExp, string][] = [
  [/opus/i, '$$$ · Most capable. Best for hard questions; costs the most.'],
  [/sonnet/i, '$$ · Balanced between quality and cost.'],
  [/haiku/i, '$ · Fast and low cost. Good for everyday questions.'],
]

export function modelName(id: string): string {
  const m = /^claude-([a-z]+)-(\d+)(?:-(\d+))?(?:-\d{8})?$/i.exec(id)
  if (!m?.[1] || !m[2]) return id
  const family = m[1].charAt(0).toUpperCase() + m[1].slice(1)
  return `Claude ${family} ${m[2]}${m[3] ? `.${m[3]}` : ''}`
}

export function modelOption(id: string) {
  return {
    value: id,
    label: modelName(id),
    description:
      MODEL_FAMILIES.find(([pattern]) => pattern.test(id))?.[1] ??
      'Check its price with your AI company before switching.',
  }
}

export const ALIAS_OPTIONS: Record<string, string[]> = {
  'data_source.type': ['csv'],
}

export const GROUP_LISTS: Record<string, { anyCase: boolean }> = {
  'session_telemetry.required_for_groups': { anyCase: true },
  'corporate_memory_v2.knowledge_groups': { anyCase: false },
  'people.hidden_groups': { anyCase: false },
  'people.unlisted_groups': { anyCase: false },
}

export const TOOL_LISTS: readonly string[] = ['mcp_edge_identity.tool_allowlist']

export const TOOL_NOT_SERVED = 'Not recognised'

export const TOOL_GROUP_OTHER = 'Other built-in tools'

export const TOOL_NAME = {
  test: (value: string) => /^[A-Za-z0-9_.:/-]+$/.test(value),
  example: 'query',
}

export const EMPTY_LABELS: Record<string, string> = {
  'auth.allowed_domain': 'any domain',
  'graph.document_status_attributes': 'the built-in list',
  'graph.document_status_routes': 'the built-in list',
  'graph.provisional_document_statuses': 'the built-in list',
  'mcp_edge_identity.tool_allowlist': 'no tools listed',
  'security.ssrf_allowed_hosts': 'none, every private address is refused',
}

export const SYNONYMS: Record<string, string[]> = {
  llm: ['ai', 'model'],
  gpt: ['openai'],
  claude: ['anthropic'],
  smtp: ['email'],
  mail: ['email'],
  sso: ['saml', 'oauth', 'entra', 'okta'],
  login: ['sign', 'sso'],
  microsoft: ['entra', 'sso'],
  entra: ['sso', 'microsoft'],
  cheaper: ['model', 'cost'],
  cheap: ['model', 'cost'],
  storage: ['store', 'file'],
  signin: ['sign'],
  logo: ['branding'],
  brand: ['branding'],
  rename: ['name', 'brand'],
  password: ['secret'],
  token: ['secret'],
  cost: ['spend', 'cap'],
  budget: ['spend'],
  bq: ['bigquery'],
  kbc: ['keboola'],
  url: ['link'],
  tier: ['model'],
  copilot: ['chat'],
}

const brand = (view: SettingsView) => text(view('instance.brand')) || 'Agnes'

export function inUse(key: string, view: SettingsView): string | undefined {
  switch (key) {
    case 'ai.model':
      return `${BUILT_IN_MODEL} (built-in default). Web chat uses its own model.`
    case 'session_analysis.model':
    case 'artifacts.code_review.model':
      return `The default AI model (${text(view('ai.model')) || BUILT_IN_MODEL})`
    case 'extraction.facts.model':
      return BUILT_IN_MODEL
    case 'corporate_memory_v2.model':
      return text(view('ai.provider')) === 'openai_compat'
        ? `The analysis model (${text(view('session_analysis.model')) || text(view('ai.model')) || BUILT_IN_MODEL})`
        : 'claude-haiku-5-5, or the analysis model if the provider lacks it'
    case 'issue_triage.model':
      return text(view('ai.provider')) === 'openai_compat'
        ? `The default AI model (${text(view('ai.model')) || BUILT_IN_MODEL})`
        : 'claude-sonnet-5-5, or the default AI model if the provider lacks it'
    case 'auth.allowed_domain':
      return 'Any domain'
    case 'instance.name':
      return text(view('instance.brand')) || 'AI Harness (built-in placeholder)'
    case 'instance.brand':
      return 'Agnes'
    case 'instance.brand_short':
      return `The product name (${brand(view)})`
    case 'instance.copyright':
      return 'Nothing. The credit line is hidden.'
    case 'instance.logo_svg':
      return `The built-in logo with “${brand(view)}” as text`
    case 'instance.logo_mark_svg':
      return `The first letter of the product name (${brand(view).charAt(0)})`
    case 'instance.favicon':
      return 'The built-in Agnes icon'
    case 'instance.workspace_dir':
      return `~/${brand(view).replace(/[^A-Za-z0-9]/g, '') || 'Agnes'}`
    default:
      return undefined
  }
}

export const SHOWS_IN: Record<string, string> = {
  'instance.name':
    'Shows in: browser tab, sign-in page heading, under the logo in the side menu, sender name on sign-in emails',
  'instance.brand': 'Shows in: home page welcome, footer, side menu, setup and connect pages',
  'instance.brand_short':
    'Shows in: mid-sentence copy, like “How Agnes works” in the help menu and “Call me …” on the home page',
  'instance.subtitle':
    "Shows in: the instructions in each analyst's workspace (“Operated by …”), not on any page",
  'instance.copyright': 'Shows in: footer (“Deployed by …”) and sign-in page (“Operated by …”)',
  'instance.logo_svg': 'Shows in: side menu, sign-in card, chat welcome',
  'instance.logo_mark_svg':
    'Shows in: collapsed side menu and chat welcome. Only used together with the full logo.',
  'instance.favicon': 'Shows in: browser tab icon',
  'instance.workspace_dir':
    "Shows in: the folder on each analyst's computer, and the command they type",
}

export function consequence(change: SettingsChange): string | undefined {
  const v = change.after
  switch (change.item.key) {
    case 'search.embeddings.builtin_model':
      return v === 'keboola-gpu'
        ? "Saving replaces the embedding and re-ranking model settings with this server's Keboola GPU setup. Sent to that service: the access key stored now (search/api_key); text of documents and artifacts; search queries and the text found for them; and the Brain's open knowledge questions, source gaps and the memory items compared with them."
        : change.before === 'keboola-gpu'
          ? 'The embedding and re-ranking model settings that Keboola GPU filled in are emptied.'
          : undefined
    case 'search.embeddings.provider':
      return v
        ? `Unless an address is typed, sent to ${String(v)}, with its own key and never the search key: text of documents and artifacts; search queries; and, with a bge-m3 model, the Brain's open knowledge questions, source gaps and the memory items compared with them.`
        : undefined
    case 'search.reranker.provider':
      return v
        ? `Unless an address is typed, sent to ${String(v)}, with its own key and never the search key: search queries and the text found for them.`
        : undefined
    case 'ai.provider':
      return v === 'vertex'
        ? 'AI calls go through your Google Cloud project instead of an AI key. They need the Vertex project under Advanced settings; without it, summaries, analysis and checks stop working.'
        : v === 'openai_compat'
          ? 'AI calls go to your own gateway. They need its address under Advanced settings; without it, summaries, analysis and checks stop working.'
          : undefined
    case 'auth.allowed_domain':
      return empty(v)
        ? 'Where Google or Microsoft sign-in is on, anyone with such an account can sign in and gets an account. Email links stop creating accounts for new people.'
        : "People signing in with Google or Microsoft whose email domain isn't listed are turned away, including people who already have an account. Email links create accounts only for listed domains. Password sign-in isn't affected."
    case 'auth.providers':
      return "Sign-in methods left off the list disappear from the sign-in page. If none of the listed methods is set up, new people can't get in at all."
    case 'auth.keboola.project_id':
      return 'People and tokens from any other Keboola project are turned away. Left empty, Keboola sign-in stops working.'
    case 'auth.keboola.allowed_roles':
      return "Keboola users whose project role isn't listed (for example guest or read-only) can't sign in. Empty allows every role."
    case 'auth.keboola.multi_project_mode':
      return v === 'disabled'
        ? 'Only members of the one Keboola project above can sign in.'
        : `Members of other Keboola projects can sign in too, and their projects get imported${v === 'auto' ? ' automatically on every sign-in' : ''}.`
    case 'auth.keboola.allow_token_header':
      return v
        ? 'Scripts and tools can sign in by sending a Keboola master token.'
        : 'Scripts and tools that sign in with a Keboola token stop working.'
    case 'auth.microsoft.group_sync_enabled':
      return v
        ? "Every Microsoft sign-in asks for an extra permission your Entra admin must approve. People's groups, and the access they grant, are rewritten from Entra at each sign-in."
        : 'Groups stop syncing from Entra. People keep the groups they have now.'
    case 'retention.session_transcripts_days':
      return typeof v === 'number' && v > 0
        ? `Session transcripts older than ${v} days are deleted for good, including ones that exist now. Web chats stay in their owners' chat history.`
        : undefined
    case 'server.public_url':
      return `Every link ${currentBrand().full} generates uses this address: Slack links, MCP connect links, embedded artifacts and app links. A wrong value breaks all of them.`
    case 'instance.custom_scripts':
      return 'This code runs on every page for every person, including the sign-in page. Broken code can break the app for everyone.'
    case 'instance.logo_svg':
      return 'The markup is placed as-is on every page and the sign-in page. Broken markup breaks the layout for everyone.'
    case 'instance.logo_mark_svg':
      return 'The markup is placed as-is in the side menu for everyone. Broken markup breaks the layout.'
    case 'instance.overview':
      return "This HTML appears as-is on everyone's home page."
    case 'wallet.network':
      return v === 'base'
        ? 'The next wallet you set up uses the live network, so its purchases spend real money (USDC). The current wallet keeps its network.'
        : 'The next wallet you set up uses the test network with test money. The current wallet keeps its network.'
    default:
      return undefined
  }
}

export function groupNote(group: string, view: SettingsView): string | undefined {
  const main = text(view('data_source.type'))
  switch (group) {
    case 'Data source':
      return 'The main data source decides where new tables are listed from and which health check runs. Tables from other sources keep working either way.'
    case 'BigQuery':
      return `These apply to every BigQuery table, whatever the main data source is.${
        main !== 'bigquery'
          ? ` Table listing and the BigQuery health check only run when the main data source is BigQuery (now: ${OPTION_LABELS[main || 'local'] ?? main}).`
          : ''
      }`
    case 'Databricks':
      return 'These apply to every Databricks table, whatever the main data source is.'
    case 'Snowflake':
      return 'These apply to every Snowflake table, whatever the main data source is.'
    case 'Chat models':
      return 'These set the models chat runs on. Pick the three tiers all from Claude, or all from your other providers: OpenAI on its own, or OpenAI-compatible and Google Cloud (Vertex AI) together.'
    case 'Keboola':
      return `Used for Keboola tables, and as the fallback address for Keboola sign-in.${main === 'keboola' ? ' Keboola is the main data source.' : ''}`
    default:
      return undefined
  }
}

export const EXAMPLES: Record<string, string> = {
  'ai.prices': '{\n  "gemini-2.5-flash": "input=0.30 output=2.50 cache_read=0.03"\n}',
  'ai.providers':
    '{\n  "eu-gateway": {\n    "provider": "openai_compat",\n    "base_url": "https://llm.eu.example.com/v1",\n    "models": ["mistral-large-2"]\n  }\n}',
  'ai.vertex.model_regions': '{\n  "claude-haiku-5-5": "us-east5"\n}',
  'connectors.globals': '{\n  "AGNES_INSTANCE_BRAND": "Acme"\n}',
}

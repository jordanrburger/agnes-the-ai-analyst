import { formatBytes, formatNumber } from '../../patterns/numberFormat'
import { pluralize } from '../../patterns/pluralize'
import type { AgentAccessProblem } from './types'
import { currentBrand } from '../../brand'

const FIX = 'Fix agnes-config/views.json, deploy the app, then sync again.'
const FILE_MAX_BYTES = 262144

type Fields = Record<string, string>
type Message = (fields: Fields) => string

function fieldsOf(detail: AgentAccessProblem['detail']): Fields {
  if (detail && typeof detail === 'object') {
    return Object.fromEntries(Object.entries(detail).map(([key, value]) => [key, String(value)]))
  }
  if (typeof detail !== 'string') return {}
  const fields: Fields = {}
  for (const part of detail.split(/,\s+(?=[a-z_]+=)/)) {
    const at = part.indexOf('=')
    if (at > 0) fields[part.slice(0, at).trim()] = part.slice(at + 1).trim()
  }
  return fields
}

function named(kind: string, fields: Fields): string {
  const name = fields[kind]
  return name ? `${kind} "${name}"` : `A ${kind}`
}

function limit(fields: Fields, fallback: number): number {
  const value = Number(fields.max)
  return Number.isFinite(value) && value > 0 ? value : fallback
}

function tooMany(noun: string, fallback: number): Message {
  return (f) =>
    `The file declares more than ${pluralize(limit(f, fallback), noun)}. Remove some, then deploy and sync.`
}

function about(fields: Fields): string {
  return fields.field ? ` (the "${fields.field}" field)` : ''
}

function expected(fields: Fields, fallback: string): string {
  return fields.expected ?? fallback
}

const MESSAGES: Record<string, Message> = {
  manifest_missing: () =>
    "agnes-config/views.json is not in the app's deployed version. The description is read from the version that is running, not from a draft or an undeployed commit. Commit the file, deploy the app, then sync again.",
  manifest_external_repo: () =>
    `This app is hosted from an external repository, and ${currentBrand().full} reads a description only from the repository it hosts itself. Agents cannot read this app.`,
  views_file_unreadable: () =>
    "agnes-config/views.json could not be read from the app's deployed version. Check that the file is saved as UTF-8 JSON, then deploy and sync again.",
  app_not_running: () =>
    'The app is not running, so its description could not be read. Start the app, then sync again.',
  app_unreachable: () => 'The app could not be reached. Check that it is running, then sync again.',
  views_file_invalid_json: (f) =>
    `agnes-config/views.json is not valid JSON${f.error ? `: ${f.error}` : ''}. ${FIX}`,
  views_file_invalid_shape: (f) =>
    `agnes-config/views.json has the wrong shape: ${expected(f, 'it must be a JSON object whose "views", "tabs", "metrics", "charts" and "actions" are lists')}. ${FIX}`,
  views_file_too_large: () =>
    `agnes-config/views.json is larger than ${formatBytes(FILE_MAX_BYTES)}. Shorten it, then deploy and sync.`,
  views_file_too_many_views: tooMany('view', 50),
  views_file_too_many_tabs: tooMany('tab', 20),
  views_file_too_many_metrics: tooMany('metric', 50),
  views_file_too_many_charts: tooMany('chart', 50),
  views_file_too_many_ui_targets: tooMany('UI target', 30),
  about_missing: () => `Add an "about" text saying what the app is for. ${FIX}`,
  about_invalid: () => `The "about" text must be a string of at most 2000 characters. ${FIX}`,
  nothing_declared: () => `Declare at least one view or metric. ${FIX}`,
  view_name_invalid: () =>
    `A view name must be lowercase letters, digits, "_" or "-", start with a letter and be at most 64 characters. ${FIX}`,
  view_name_duplicate: () => `Two views have the same name. ${FIX}`,
  view_description_invalid: (f) =>
    `The description of ${named('view', f)} must be text of at most 500 characters. ${FIX}`,
  view_source_invalid: (f) => `${named('view', f)} needs exactly one of "sql" or "table". ${FIX}`,
  view_sql_invalid: (f) =>
    f.message
      ? `${named('view', f)} has SQL that does not parse: ${f.message}. ${FIX}`
      : `${named('view', f)} needs a non-empty "sql" of at most 20000 characters. ${FIX}`,
  view_sql_not_a_select: (f) =>
    `${named('view', f)} must be one read-only SELECT statement. ${FIX}`,
  view_sql_placeholder_unsupported: (f) =>
    `The SQL of ${named('view', f)} uses a placeholder ${currentBrand().full} cannot fill${f.sql_placeholder ? ` (${f.sql_placeholder})` : ''}. Use :name with 1–64 lowercase letters, digits or underscores, starting with a letter. ${FIX}`,
  view_sql_undeclared_parameter: (f) =>
    `${named('view', f)} uses ${f.parameters ?? 'a parameter'} in its SQL but does not declare it under "parameters". ${FIX}`,
  view_parameter_unused: (f) =>
    `${named('view', f)} declares ${f.parameters ?? 'a parameter'} but its SQL never uses it as :name. ${FIX}`,
  view_parameters_invalid: (f) =>
    `${named('view', f)} has an invalid "parameters" list; it must be a list of at most ${limit(f, 20)}. ${FIX}`,
  view_parameter_invalid: (f) =>
    `${named('view', f)} has an invalid parameter${f.parameter ? ` "${f.parameter}"` : ''}${about(f)}. A parameter needs a name and a type (string, number or date). ${FIX}`,
  view_parameter_duplicate: (f) => `${named('view', f)} declares the same parameter twice. ${FIX}`,
  view_table_invalid: (f) =>
    `${named('view', f)} names a table that is not a valid table reference. ${FIX}`,
  view_table_with_parameters: (f) =>
    `${named('view', f)} shows a whole table, so it cannot have parameters. ${FIX}`,
  view_row_limit_invalid: (f) =>
    `${named('view', f)} has an invalid "row_limit": a whole number from 1 to ${formatNumber(limit(f, 5000))}. ${FIX}`,
  action_name_invalid: () =>
    `An action name must be lowercase letters, digits, "_" or "-", start with a letter and be at most 64 characters. ${FIX}`,
  action_name_duplicate: () => `Two actions have the same name. ${FIX}`,
  action_description_invalid: (f) =>
    `${named('action', f)} needs a description of at most 500 characters. ${FIX}`,
  action_method_invalid: (f) =>
    `${named('action', f)} needs a "method": POST, PUT, PATCH or DELETE. ${FIX}`,
  action_path_invalid: (f) =>
    `${named('action', f)} needs a "path" inside the app that starts with "/", for example "/api/notes". ${FIX}`,
  action_path_undeclared_parameter: (f) =>
    `The path of ${named('action', f)} uses {${f.parameter ?? 'name'}} but no parameter with that name is declared. ${FIX}`,
  action_path_parameter_invalid: (f) =>
    `The path of ${named('action', f)} uses {${f.parameter ?? 'name'}}, which must be a required text or date parameter, or have a default. ${FIX}`,
  action_parameters_invalid: (f) =>
    `${named('action', f)} has an invalid "parameters" list. ${FIX}`,
  action_parameter_duplicate: (f) =>
    `${named('action', f)} declares the same parameter twice. ${FIX}`,
  action_invalid: (f) =>
    `${named('action', f)} is not a valid action${about(f)}${f.expected ? `: ${f.expected}` : ''}. ${FIX}`,
  identity_headers_missing: () =>
    `The file declares actions, so it also needs "identity_headers", for example {"x-user-email": "{email}"}. ${FIX}`,
  identity_headers_invalid: () =>
    `"identity_headers" must be an object of header names to templates. ${FIX}`,
  identity_header_name_invalid: (f) =>
    `The header ${f.header ? `"${f.header}" ` : ''}must be lowercase, start with "x-" and not start with "x-agnes". ${FIX}`,
  identity_header_value_invalid: (f) =>
    `The value of header ${f.header ? `"${f.header}" ` : ''}may use only {email}, {name}, {id}, {agent} and {acting_as}. ${FIX}`,
  metric_view_unknown: (f) =>
    `${named('metric', f)} refers to a view that the file does not declare. ${FIX}`,
  chart_metric_unknown: (f) =>
    `${named('chart', f)} refers to a metric that the file does not declare. ${FIX}`,
  metric_duplicate: () => `Two metrics have the same name. ${FIX}`,
  chart_duplicate: () => `Two charts have the same name. ${FIX}`,
  tab_duplicate: () => `Two tabs have the same id. ${FIX}`,
  tab_invalid: () => `A tab needs an "id" and a "label". ${FIX}`,
  metric_invalid: () => `A metric needs a "name" and a "label". ${FIX}`,
  chart_invalid: () => `A chart needs a "name" and a "title". ${FIX}`,
  ui_invalid: (f) =>
    `The "ui" section has keys ${currentBrand().full} does not know${f.keys ? `: ${f.keys}` : ''}. It may hold only "targets". ${FIX}`,
  ui_target_invalid: (f) =>
    `${f.target ? `UI target "${f.target}"` : 'A UI target'} is not valid${about(f)}${f.keys ? `: unknown keys ${f.keys}` : ''}${f.expected ? `: ${f.expected}` : ''}. ${FIX}`,
  ui_target_name_invalid: () =>
    `A UI target name must be lowercase letters, digits, "_" or "-", start with a letter and be at most 64 characters. ${FIX}`,
  ui_target_name_duplicate: () => `Two UI targets have the same name. ${FIX}`,
  ui_target_description_invalid: (f) =>
    `${f.target ? `UI target "${f.target}"` : 'A UI target'} needs a description of at most 500 characters. ${FIX}`,
  ui_target_kind_invalid: (f) =>
    `${f.target ? `UI target "${f.target}"` : 'A UI target'} needs a "kind": navigate, open, fill or click. ${FIX}`,
  ui_target_parameters_invalid: (f) =>
    `${f.target ? `UI target "${f.target}"` : 'A UI target'} has an invalid "parameters" list. ${FIX}`,
  ui_target_parameter_duplicate: (f) =>
    `${f.target ? `UI target "${f.target}"` : 'A UI target'} declares the same parameter twice. ${FIX}`,
}

function humanCode(code: string): string {
  const text = code.replace(/_/g, ' ')
  return text.charAt(0).toUpperCase() + text.slice(1)
}

function tabUnknown(code: string, fields: Fields): string | null {
  const match = /^(view|metric|chart|action|ui_target)_tab_unknown$/.exec(code)
  if (!match) return null
  const source = match[1] ?? ''
  const kind = source === 'ui_target' ? 'target' : source
  const name = fields[kind] ?? fields[source]
  return `${name ? `${kind} "${name}"` : `A ${kind}`} is on tab "${fields.tab ?? ''}", which the file does not declare under "tabs". ${FIX}`
}

function sentence(text: string): string {
  if (text.startsWith('agnes-config/')) return text
  return text.charAt(0).toUpperCase() + text.slice(1)
}

export function problemText(problem: AgentAccessProblem): string {
  return sentence(describe(problem))
}

function describe(problem: AgentAccessProblem): string {
  const fields = fieldsOf(problem.detail)
  const known = MESSAGES[problem.code]
  if (known) return known(fields)
  const tab = tabUnknown(problem.code, fields)
  if (tab) return tab
  const detail = typeof problem.detail === 'string' ? problem.detail.trim() : ''
  if (detail && /\s/.test(detail) && !/^[a-z_]+=/.test(detail)) return detail
  return `${humanCode(problem.code)}${detail ? ` (${detail})` : ''}. ${FIX}`
}

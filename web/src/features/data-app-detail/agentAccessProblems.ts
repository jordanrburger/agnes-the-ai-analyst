import type { AgentAccessProblem } from './types'

const FIX = 'Fix agnes-config/views.json, deploy the app, then sync again.'

type Fields = Record<string, string>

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
  return name ? `${kind} "${name}"` : `a ${kind}`
}

type Message = (fields: Fields) => string

const MESSAGES: Record<string, Message> = {
  manifest_missing: () =>
    "agnes-config/views.json is not in the app's deployed version. The description is read from the version that is running, not from a draft or an undeployed commit. Commit the file, deploy the app, then sync again.",
  app_not_running: () =>
    'The app is not running, so its description could not be read. Start the app, then sync again.',
  app_unreachable: () => 'The app could not be reached. Check that it is running, then sync again.',
  views_file_invalid_json: (f) =>
    `agnes-config/views.json is not valid JSON${f.error ? `: ${f.error}` : ''}. ${FIX}`,
  views_file_invalid_shape: () =>
    `agnes-config/views.json must be a JSON object with "views", "tabs", "metrics", "charts" and "actions" as lists. ${FIX}`,
  views_file_too_large: () =>
    `agnes-config/views.json is larger than 256 KiB. Shorten it, then deploy and sync.`,
  views_file_too_many_views: (f) =>
    `The file declares more than ${f.max ?? 50} views. Remove some, then deploy and sync.`,
  views_file_too_many_actions: (f) =>
    `The file declares more than ${f.max ?? 20} actions. Remove some, then deploy and sync.`,
  views_file_too_many_tabs: (f) =>
    `The file declares more than ${f.max ?? 20} tabs. Remove some, then deploy and sync.`,
  views_file_too_many_metrics: (f) =>
    `The file declares more than ${f.max ?? 50} metrics. Remove some, then deploy and sync.`,
  views_file_too_many_charts: (f) =>
    `The file declares more than ${f.max ?? 50} charts. Remove some, then deploy and sync.`,
  views_file_too_many_ui_targets: (f) =>
    `The file declares more than ${f.max ?? 30} UI targets. Remove some, then deploy and sync.`,
  about_missing: () => 'Add an "about" text saying what the app is for. ' + FIX,
  about_invalid: () => 'The "about" text must be a string of at most 2000 characters. ' + FIX,
  nothing_declared: () => 'Declare at least one view or metric. ' + FIX,
  view_name_invalid: () =>
    `A view name must be lowercase letters, digits, "_" or "-", start with a letter and be at most 64 characters. ${FIX}`,
  view_name_duplicate: () => `Two views have the same name. ${FIX}`,
  view_description_invalid: (f) =>
    `The description of ${named('view', f)} must be text of at most 500 characters. ${FIX}`,
  view_source_invalid: (f) => `${named('view', f)} needs exactly one of "sql" or "table". ${FIX}`,
  view_sql_invalid: (f) =>
    `${named('view', f)} needs a non-empty "sql" of at most 20000 characters. ${FIX}`,
  view_sql_not_a_select: (f) =>
    `${named('view', f)} must be one read-only SELECT statement. ${FIX}`,
  view_sql_undeclared_parameter: (f) =>
    `${named('view', f)} uses ${f.parameters ?? 'a parameter'} in its SQL but does not declare it under "parameters". ${FIX}`,
  view_parameter_unused: (f) =>
    `${named('view', f)} declares ${f.parameters ?? 'a parameter'} but its SQL never uses it as :name. ${FIX}`,
  view_parameters_invalid: (f) =>
    `${named('view', f)} has an invalid "parameters" list (at most ${f.max ?? 20}). ${FIX}`,
  view_parameter_invalid: (f) =>
    `${named('view', f)} has an invalid parameter. A parameter needs a name and a type (string, number or date). ${FIX}`,
  view_parameter_duplicate: (f) => `${named('view', f)} declares the same parameter twice. ${FIX}`,
  view_table_invalid: (f) =>
    `${named('view', f)} names a table that is not a valid table reference. ${FIX}`,
  view_table_with_parameters: (f) =>
    `${named('view', f)} shows a whole table, so it cannot have parameters. ${FIX}`,
  view_row_limit_invalid: (f) =>
    `${named('view', f)} has an invalid "row_limit" (a whole number from 1 to ${f.max ?? 5000}). ${FIX}`,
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
  action_invalid: (f) => `${named('action', f)} is not a valid action object. ${FIX}`,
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
  ui_target_kind_invalid: (f) =>
    `UI target ${f.target ? `"${f.target}" ` : ''}needs a "kind": navigate, open, fill or click. ${FIX}`,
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

export function problemText(problem: AgentAccessProblem): string {
  const fields = fieldsOf(problem.detail)
  const known = MESSAGES[problem.code]
  if (known) return known(fields)
  const tab = tabUnknown(problem.code, fields)
  if (tab) return tab
  const detail = typeof problem.detail === 'string' ? problem.detail.trim() : ''
  if (detail && /\s/.test(detail) && !/^[a-z_]+=/.test(detail)) return detail
  return `${humanCode(problem.code)}${detail ? ` (${detail})` : ''}. ${FIX}`
}

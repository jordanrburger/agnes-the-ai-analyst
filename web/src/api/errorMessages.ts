import { ApiError, rawDetail } from './errors'
import { formatBytes as bytesText } from '../patterns/numberFormat'
import { pluralize } from '../patterns/pluralize'
import { currentBrand } from '../brand'

type Info = Record<string, unknown>
type Message = string | ((info: Info) => string)

const NAME_RULES =
  'use letters, digits and underscores, start with a letter or underscore, and keep it to 64 characters or fewer'
const RELOAD = 'Reload the page and try again.'

function formatBytes(value: unknown): string {
  const bytes = Number(value)
  return Number.isFinite(bytes) && bytes > 0 ? bytesText(bytes) : ''
}

function reservedName(info: Info): string {
  const name = typeof info.name === 'string' ? info.name : ''
  return !name || name.toUpperCase().startsWith('AGNES_')
    ? 'Names starting with AGNES_ are reserved by the platform. Pick another name.'
    : 'That name is reserved by the platform. Pick another name.'
}

function sentence(value: unknown): string {
  const text = typeof value === 'string' ? value.replace(/^Value error, /, '').trim() : ''
  if (!text) return ''
  const capitalized = text.charAt(0).toUpperCase() + text.slice(1)
  return /[.!?]$/.test(capitalized) ? capitalized : `${capitalized}.`
}

function joined(value: unknown): string {
  return Array.isArray(value) ? value.join(', ') : ''
}

const FILES_UNAVAILABLE_BY_REASON: Record<string, string> = {
  object_store_not_configured:
    'File storage is not set up on this instance. Ask an admin to configure it in Server config, Data apps.',
  gcs_unavailable:
    "File storage could not reach Google Cloud Storage. Ask an admin to check the instance's service account access to the bucket.",
  local_root_invalid:
    'The folder for app files is not usable. Ask an admin to check the files location in Server config, Data apps.',
}

export function filesUnavailableMessage(reason: unknown): string {
  return (
    (typeof reason === 'string' ? FILES_UNAVAILABLE_BY_REASON[reason] : undefined) ??
    'File storage is not available on this instance right now. Ask an admin to check it in Server config, Data apps.'
  )
}

export function audienceExceededMessage({ message, hint }: Info): string {
  const reason =
    typeof message === 'string' && message.trim()
      ? message.trim()
      : "The service account for this artifact's live data cannot serve everyone selected."
  const nextStep =
    typeof hint === 'string' && hint.trim()
      ? hint.trim()
      : "Remove the affected recipients or ask an admin to widen the service account's audience."
  return `${reason}${/[.!?]$/.test(reason) ? '' : '.'} ${nextStep}`
}

function idleLimit(seconds: number): string | null {
  if (!Number.isFinite(seconds) || seconds < 60) return null
  const hours = seconds / 3600
  return Number.isInteger(hours)
    ? pluralize(hours, 'hour')
    : pluralize(Math.floor(seconds / 60), 'minute')
}

const MESSAGES: Record<string, Message> = {
  item_changed: 'This fact changed since the page loaded. Reload the page to see what it says now.',
  full_data_access_required:
    'This needs Full data access, which only a super admin grants. Ask one of them if your work needs it.',
  access_request_delivery_failed: 'The request could not be delivered. Try again in a few minutes.',
  access_request_destination_invalid:
    'The request form address is not set up correctly. Ask an admin to fix it.',
  access_requests_off: 'Requesting access is not turned on for this instance.',
  reason_too_long: 'The reason is too long. Keep it under 500 characters.',
  tables_required: 'Pick at least one table to ask access for.',
  tables_not_restricted: 'One of these tables is no longer restricted for you. Reload the page.',
  computers_disabled: 'Computers are not turned on for this instance. Ask an admin to enable them.',
  computers_runner_unavailable:
    'The host that runs computers is not reachable right now. Try again in a moment.',
  computer_not_ready: 'The computer is still starting. Try again in a moment.',
  computer_capacity:
    'The host that runs computers is already running as many as it allows. Try again once one has gone to sleep, or ask an admin to raise the limit.',
  computer_limit_per_owner:
    'You have reached your computer limit. Your agents can share the computer you have, or an admin can raise the limit.',
  not_a_directory: 'That is not a folder on this computer. Pick a folder from the list.',
  computers_runner_error:
    'The host that runs computers refused that. Try again, and ask an admin if it keeps failing.',
  computer_not_found: 'This computer no longer exists. Pick another one from the list.',
  computer_kind_unavailable:
    'This instance cannot run that kind of computer. Pick another kind or leave it on automatic.',
  computer_busy:
    'An agent is working on this computer. Wait for its turn to finish, or stop it in the conversation, then try again.',
  restore_incomplete:
    'The restore did not finish and the computer is asleep. Restore the snapshot again before using it.',
  snapshot_not_found: 'That snapshot no longer exists. Reload the list and pick another.',
  computer_no_room:
    'The host has no room for another computer. Remove one you do not use, or ask an admin to make room.',
  nothing_recorded: 'Nothing was recorded. Do the task on the screen, then stop and save again.',
  screen_not_held: 'Take control of the screen first, then try again.',
  recording_in_progress: 'This computer is already recording. Stop and save it first.',
  recording_not_found: 'That recording no longer exists on this computer.',
  already_saved: 'That recording is already saved as a draft skill in your Library.',
  test_in_progress: 'A test run is already going on this computer. Wait for it to finish.',
  computer_browser_disabled: 'Computer browsers are not turned on for this instance.',
  login_exists: 'That username is already saved for that site.',
  login_not_found: 'That saved login no longer exists.',
  too_many_logins: 'This computer holds as many saved logins as allowed. Remove one first.',
  invalid_site: 'Enter a site such as example.com or https://app.example.com.',
  computer_not_running: 'The computer is asleep. Start it first.',
  hand_request_replaced: 'That request was answered or replaced by a newer one.',
  computer_held: 'Hand the screen back on the computer first, then ask the agent again.',
  hand_request_without_conversation: 'No conversation is waiting on that request any more.',
  reopen_not_delivered:
    'The agent could not be asked right now, maybe because of a usage limit. The request stays open; try again later.',
  agent_not_owned: 'You can only give a computer to agents you own.',
  bad_container_name: 'That service name is not valid.',
  slug_exists: 'An app with this slug already exists. Pick another slug.',
  invalid_slug:
    'Use 2 to 40 lowercase letters, digits and hyphens for the slug, not starting or ending with a hyphen.',
  reserved_slug: 'That slug is reserved by the platform. Pick another slug.',
  slug_not_cookie_safe: 'That slug cannot be used in an app address. Pick a shorter, simpler slug.',
  app_quota_exceeded:
    'You have reached the number of apps you can create. Delete an app you no longer need, or ask an admin to raise the limit.',
  create_in_progress: 'This app is still being created. Wait a moment and try again.',
  operation_in_progress: 'Another operation on this app is still running. Try again in a moment.',
  data_apps_disabled: 'Data apps are not turned on for this instance. Ask an admin to enable them.',
  data_app_not_found:
    'This app no longer exists, or you no longer have access to it. Go back to the list of apps.',
  linked_app_not_hosted: () =>
    `This app runs outside ${currentBrand().full}, so deploying, stopping and logs do not apply to it.`,
  linked_app_has_no_runtime: () =>
    `This app runs outside ${currentBrand().full}, so hosting settings do not apply to it.`,
  external_url_required: 'Enter the address of the external app.',
  invalid_external_url: 'Enter a full http(s) address for the external app.',
  external_url_requires_linked: 'An address can only be set on a linked app.',
  invalid_repo_mode: () => `Choose whether the app is hosted by ${currentBrand().full} or linked.`,
  nothing_to_update: 'There is nothing to save yet. Change something first.',
  owner_cannot_author:
    "The app's owner is no longer allowed to build apps, so code cannot be pushed to this app. Ask an admin to add the owner to a group with Build apps in Access.",
  not_a_draft: 'This action only applies to a draft.',
  parent_is_draft: 'A draft cannot have its own drafts. Create the draft from the main app.',
  invalid_branch: 'That branch name cannot be used. Pick a simpler branch name.',
  parent_has_no_main:
    "This app has no code yet. Push your code to the app's git repository first, then create the draft.",
  deploy_empty_repo:
    "This app has no code yet. Push your code to the app's git repository first, then deploy again. The Data apps guide shows how to get the git address and credentials.",
  dev_requires_draft: 'A development deploy is only available for a draft.',
  deploy_check_failed: 'The deploy check found a problem with the app. Fix it and deploy again.',
  deploy_check_unavailable_external_repo:
    'The deploy check cannot run for an app from an external repository.',
  app_failed_to_start:
    'The app was deployed but did not start. Open the logs to see why, fix it and deploy again.',
  runner_unavailable:
    'The app runner is not reachable right now. Try again in a moment, or ask an admin.',
  runner_error:
    'The app runner reported a problem. Try again in a moment; if it keeps failing, ask an admin to check the runner.',
  invalid_name: (info) =>
    typeof info.message === 'string' && info.message
      ? info.message
      : `Use 1 to ${Number(info.max_length) || 100} characters for the name.`,
  invalid_description: (info) =>
    `Keep the description to ${Number(info.max_length) || 500} characters or fewer.`,
  invalid_sleep_mode: (info) => {
    const valid = joined(info.valid)
    return valid ? `Choose a sleep mode: ${valid}.` : 'Choose a valid sleep mode.'
  },
  invalid_deploy_mode: (info) => {
    const valid = joined(info.valid)
    return valid ? `Choose a deploy mode: ${valid}.` : 'Choose a valid deploy mode.'
  },
  invalid_sha: 'That commit id is not valid. Use 4 to 64 hexadecimal characters.',
  invalid_data_package_ids: (info) => {
    const unknown = joined(info.unknown)
    const duplicates = joined(info.duplicates)
    if (unknown && duplicates)
      return `Some data packages do not exist (${unknown}) and some are listed twice (${duplicates}).`
    if (unknown) return `Some data packages do not exist: ${unknown}. Pick packages from the list.`
    if (duplicates) return `Each data package can be listed once. Listed twice: ${duplicates}.`
    return 'Pick data packages from the list.'
  },
  env_unset_conflict: (info) => {
    const names = joined(info.names)
    return names
      ? `You cannot set and remove the same variable in one save: ${names}.`
      : 'You cannot set and remove the same variable in one save.'
  },
  idempotency_key_conflict:
    'That idempotency key was already used with different rows. Use a new key.',
  invalid_app_size: 'Pick one of the available sizes: xsmall, small, medium or large.',
  admin_required_for_app_size:
    'Only an admin can change the size of an app. Ask an admin to do it.',
  idle_timeout_range: 'Choose an idle time between 1 minute and 48 hours.',
  idle_timeout_above_limit: (info) => {
    const limit = idleLimit(Number(info.max_idle_timeout_s))
    return limit
      ? `Choose an idle time of ${limit} or less, or ask an admin to set a longer one.`
      : 'That idle time is longer than owners can set. Ask an admin to set it.'
  },
  admin_required_for_pause: 'Only an admin can set pause mode. Ask an admin to do it.',
  stop_paused_after_above_limit: (info) => {
    const limit = idleLimit(Number(info.stop_paused_after_s))
    return limit
      ? `Choose ${limit} or less, or ask an admin to keep the app's memory longer.`
      : "Only an admin can keep a paused app's memory that long. Ask an admin to set it."
  },
  invalid_env_name: `Variable names ${NAME_RULES}.`,
  reserved_env_name: reservedName,
  env_value_too_large: 'That value is too long. A variable value can be at most 2 KiB.',
  too_many_env_vars: 'This app has reached its limit of 64 variables. Remove one first.',
  invalid_secret_name: `Secret names ${NAME_RULES}.`,
  reserved_secret_name: reservedName,
  secret_value_too_large: 'That secret is too long. A secret value can be at most 8 KiB.',
  too_many_secrets: 'This app has reached its limit of 64 secrets. Remove one first.',
  token_owner_contains_secret:
    'This field holds the token itself. Type who owns the token, such as a team or a technical account.',
  secret_not_found: 'That secret no longer exists. Reload the page to see the current list.',
  secrets_unreadable:
    'The stored secrets could not be read. Ask an admin to check the key that protects secrets on this instance.',
  vault_key_not_configured:
    'Secrets cannot be stored because this instance has no encryption key set up. Ask an admin to configure it.',
  deployment_not_found:
    'That deployment no longer exists. Reload the page to see the current list.',
  rollback_target_not_approved:
    'That deployment has not been approved for production yet. Approve it first, then roll back to it.',
  rollback_target_not_prod: 'You can only roll back to a production deployment.',
  rollback_target_not_deployed:
    'That deployment never reached a running state, so it cannot be restored. Pick another one.',
  rollback_sha_unavailable:
    'The code of that deployment is no longer in the app repository, so it cannot be restored. Pick another deployment.',
  approve_target_already_final: 'That deployment is already approved.',
  unapprove_target_not_approved: 'That deployment is not approved, so there is nothing to revoke.',
  invalid_note: 'Keep the note to 500 characters or fewer.',
  approve_target_not_succeeded: 'Only a deployment that succeeded can be approved.',
  external_repo_sha_unsupported:
    'An app from an external repository always deploys its latest commit, so it cannot be rolled back.',
  prod_on_draft: 'A draft cannot be promoted or rolled back this way. Deploy it again instead.',
  broad_share_needs_confirmation:
    'This app is shared broadly, so this change needs your confirmation. Retry and confirm when asked.',
  service_app_share_needs_confirmation:
    'This app runs as a service account, so everyone it is shared with sees what that account can see. Retry and confirm when asked.',
  service_app_share_admin_only:
    'Only an admin shares an app that runs as a service account. Ask an admin to share it.',
  recipient_missing_package_grant:
    'Some people you share with have no access to the data this app uses. Grant them access first, or retry and confirm when asked.',
  data_app_files_unavailable: (info) => filesUnavailableMessage(info.reason),
  object_store_error: 'The file storage did not accept the request. Try again in a moment.',
  file_not_found: 'That file no longer exists. Reload the page to see the current files.',
  draft_not_found: 'That draft no longer exists. Reload the page and try again.',
  draft_changed:
    'The types changed while the proposal ran, so your changes were kept and the proposal was not applied. Propose again if you still want it.',
  draft_not_empty:
    'The draft already has types. Reload the page, then confirm that you want them replaced.',
  collection_not_found:
    'That collection no longer exists, or you cannot open it. Reload the page to see what is current.',
  invalid_yaml:
    'That is not a readable ontology file. Check that it is valid YAML with names at the top level, then try again.',
  translation_failed:
    'The ontology could not be read. Check that every type has the expected fields, then try again.',
  empty_draft: 'Add at least one entity type or relationship type first.',
  invalid_document:
    'That does not make a valid semantic model. Check the names and descriptions, then try again.',
  no_readable_documents:
    'None of these documents has readable text yet. Pick other documents, or wait until they are indexed.',
  collection_not_readable:
    'You cannot read the text of this collection. Ask its owner to share it with you, or pick another collection.',
  no_indexed_documents:
    'This collection has no indexed documents to read. Files still being processed, rejected or waiting for review do not count. Check the collection, or pick another one.',
  documents_without_text:
    'None of the newest indexed documents has readable text, for example scans without text recognition. Older documents were not checked. Pick documents by hand, or another collection.',
  llm_not_configured:
    'No language model is set up on this instance. Ask an admin to configure one in Server config, AI.',
  llm_extraction_failed: 'The language model did not answer. Try again in a moment.',
  empty_proposal:
    'The model proposed no types from these documents. Pick other documents and try again.',
  document_has_no_text: 'That document has no readable text yet. Pick another one.',
  file_locked: 'That file is being changed by someone else. Try again in a moment.',
  empty_file: 'That file is empty. Choose a file with content.',
  file_too_large: (info) => {
    const limit = formatBytes(info.max_bytes)
    return limit
      ? `That file is larger than the limit of ${limit}. Choose a smaller file.`
      : 'That file is larger than the per-file limit. Choose a smaller file.'
  },
  files_quota_exceeded: (info) => {
    const limit = Number(info.limit)
    if (info.quota === 'files' && Number.isFinite(limit))
      return `This app has reached its limit of ${limit} files. Delete a file first.`
    const size = formatBytes(info.limit)
    return size
      ? `This app has reached its storage limit of ${size}. Delete a file first.`
      : 'This app has reached its file storage limit. Delete a file first.'
  },
  content_type_not_allowed: (info) => {
    const allowed = Array.isArray(info.allowed) ? info.allowed.join(', ') : ''
    return allowed
      ? `That file type is not allowed. Allowed types: ${allowed}.`
      : 'That file type is not allowed. Choose a different file.'
  },
  content_type_mismatch:
    'The content of that file does not match its type. Check the file and choose it again.',
  invalid_path:
    'That file path is not valid. Use letters, digits, dots, dashes and underscores, with at most 16 folders.',
  service_token_cannot_delete: 'This credential cannot delete files. Use your own sign-in instead.',
  requires_postgres_backend:
    'This feature needs the Postgres app-state backend, which this instance does not use. Ask an admin.',
  policy_not_single_select: 'Write the policy as one SELECT statement in DuckDB SQL.',
  policy_forbidden_statement: 'An access policy must be read-only. Use a single SELECT statement.',
  policy_sql_string_function:
    'Functions that execute SQL from a string are not allowed in access policies. Query this table or an allowed mapping table directly.',
  policy_disallowed_construct:
    'That SQL uses a function or construct that access policies do not support. Use the policy builder or rewrite it with supported SQL.',
  policy_time_comparison:
    'Compare CURRENT_TIMESTAMP with a fixed TIMESTAMPTZ value that includes a zone offset, such as +00:00.',
  policy_cte_shadows_table:
    "Rename the WITH expression so it does not use this table's or a mapping table's name.",
  policy_qualified_table_reference:
    'Reference this table and mapping tables by their registered names, without a schema or catalog prefix.',
  policy_unlisted_table_reference:
    'A policy can read only this table and tables enabled as mapping inputs. Enable the other table as a mapping input or remove its reference.',
  policy_var_in_identifier_position:
    'Use policy variables only as values. Keep table names, column names and aliases fixed.',
  policy_unknown_variable: 'Use only $user_email, $user_id or $user_groups as policy variables.',
  policy_var_in_pattern_position:
    'Use equality or list_contains for identity variables instead of using them as LIKE or regular-expression patterns.',
  policy_function_duckdb_only: () =>
    `That function runs only on the ${currentBrand().full} server. Use a function supported by the remote data source.`,
  policy_untranspilable:
    'That policy cannot be translated for the remote data source. Simplify the SQL and preview it again.',
  policy_probe_failed:
    'The policy could not run against the current table. Check its column names and SQL types, then preview it again.',
  policy_duplicate_output_column:
    'Give each output column a unique name. Exclude the original column before replacing it with a derived value.',
  policy_mapping_unreadable:
    "A mapping table cannot be read by this policy's data source. Check its source, query mode and enforcement mode before saving.",
  resource_not_found: 'That item no longer exists, or you no longer have access to it.',
  resource_not_shareable: 'This cannot be shared.',
  audience_exceeded: audienceExceededMessage,
  group_not_shareable: 'You cannot share with that group. Pick another one.',
  unknown_user: 'No one with that email exists on this instance. Check the address.',
  invalid_level: 'Pick a valid access level.',
  collaborator_needs_confirmation:
    "This app runs with its owner's data access, so a collaborator could read and show anything the owner can reach. Retry and confirm when asked.",
  collaborator_cannot_change_data_identity:
    'Only the app owner or an admin can change whose data the app reads.',
  collaborator_cannot_change_data_packages:
    "Only the app owner or an admin can change the data packages an app that reads the owner's data is built on.",
  owner_cannot_collaborate: 'The owner already has full control of the app.',
  unknown_group: 'No group with that name exists.',
  group_not_allowed: 'That group is too broad to hold edit rights. Pick a specific group.',
  draft_has_no_collaborators: 'Collaborators are set on the app itself, not on a draft.',
  forbidden: 'You do not have permission to do that. Ask the owner of the app or an admin.',
  people_disabled: 'The People section is switched off on this instance.',
  capability_name_taken: 'You already have a capability with this name.',
  capability_name_invalid: 'Give it a name of 1 to 80 characters.',
  capability_limit: 'You already have 50 capabilities. Retire one first.',
  capability_holder_forbidden: 'You can only declare a capability for an agent you own.',
  capability_not_found: 'This capability no longer exists. Reload the page to see what is current.',
  capability_state_invalid:
    'This capability has changed meanwhile. Reload the page to see what is current.',
  capability_evidence_not_found: 'This question is no longer open.',
  capability_evidence_decided: 'You already answered this. Reload the Inbox to see it.',
  run_in_progress: (info) =>
    sentence(info.message) ||
    'This set already has a run in progress. Wait for it to end or stop it.',
  nothing_to_run: (info) =>
    sentence(info.message) || 'Nobody in this set can be asked right now. Check the people in it.',
  plan_too_large: (info) =>
    sentence(info.message) ||
    'This run is too large. Remove some questions or people and try again.',
  set_archived: (info) => sentence(info.message) || 'This set is archived. Unarchive it first.',
  checks_unavailable: (info) =>
    sentence(info.message) ||
    'The assistant could not read the expected answer right now. Nothing was saved; try again.',
  expectation_changed: (info) =>
    sentence(info.message) ||
    'Someone changed this expected answer while you edited it. Reload to see their version.',
  persona_not_permitted: (info) =>
    sentence(info.message) || "You may not view as this person, so you can't use them here.",
  persona_exists: (info) => sentence(info.message) || 'This person is already in the set.',
  persona_not_found: (info) =>
    sentence(info.message) || 'This person is no longer in the set. Reload the page.',
  too_many_sets: (info) =>
    sentence(info.message) || 'This instance has as many sets as it allows. Reuse one first.',
  too_many_questions: (info) =>
    sentence(info.message) || 'This set holds as many questions as it allows. Remove one first.',
  too_many_personas: (info) =>
    sentence(info.message) || 'This set holds as many people as it allows. Remove one first.',
  enqueue_failed: (info) =>
    sentence(info.message) || 'The run was not queued. Try again in a moment.',
  attempt_not_found: (info) =>
    sentence(info.message) || 'This answer no longer exists. Reload the page.',
  cannot_rewrite_expected: (info) => sentence(info.message) || 'Edit the expected answer by hand.',
  stale_expectation: (info) =>
    sentence(info.message) ||
    'The expected answer changed since this run. Open the answer again and decide on the newer version.',
  drift_already_decided: (info) =>
    sentence(info.message) || 'Someone already decided on this changed answer.',
  no_drift: (info) => sentence(info.message) || 'This answer has no changed figure to decide on.',
  content_hidden: (info) =>
    sentence(info.message) || 'You may not view as this person, so you cannot act on their answer.',
  no_diagnosis: (info) =>
    sentence(info.message) || 'This answer has no diagnosis to send to review.',
  diagnosis_targets_set: (info) =>
    sentence(info.message) ||
    'This miss is in the set, not in the Brain. Edit the expected answer instead.',
  review_in_progress: (info) =>
    sentence(info.message) || 'This answer is already being sent to review.',
  brain_score_disabled: (info) =>
    sentence(info.message) || 'Brain Score is switched off on this instance.',
  invalid_content: (info) => sentence(info.message) || 'Check what you entered and try again.',
  suggestion_conflict: (info) =>
    sentence(info.message) || 'This suggestion has changed meanwhile. Reload the page.',
  spend_cap_reached: (info) =>
    sentence(info.message) || 'The daily spending cap is reached. Try again tomorrow.',
  vault_key_invalid:
    'Secrets cannot be stored because the encryption key on this instance is not valid. Ask an admin to fix it.',
  too_large: (info) =>
    [sentence(info.message), sentence(info.hint)].filter(Boolean).join(' ') ||
    'That is too large for the server to accept.',
  invalid_secret: 'Use a signing secret of 16 to 512 characters.',
  secret_not_allowed: () =>
    `Only GitHub, Linear and Jira signatures use your own secret. Pick one of them or let ${currentBrand().full} make the secret.`,
  capability_evidence_choice_invalid:
    'That capability can no longer be picked. Pick another one, or answer Yes without one.',
}

const CODE_SHAPE = /^[a-z][a-z0-9_]*$/

function parseJsonObject(text: string): Info | undefined {
  if (!text.startsWith('{')) return undefined
  try {
    const parsed: unknown = JSON.parse(text)
    return parsed && typeof parsed === 'object' && !Array.isArray(parsed)
      ? (parsed as Info)
      : undefined
  } catch {
    return undefined
  }
}

function leadingCode(text: string): string | undefined {
  const lead = text.split(':')[0]?.trim() ?? ''
  return CODE_SHAPE.test(lead) ? lead : undefined
}

function inspect(error: unknown): { code?: string; info: Info; text: string } {
  const text = error instanceof Error ? error.message : ''
  const raw = error instanceof ApiError ? error.detail : undefined
  const object = raw && typeof raw === 'object' && !Array.isArray(raw) ? (raw as Info) : undefined
  const info = object ?? parseJsonObject(text) ?? {}
  if (typeof info.error === 'string') return { code: info.error, info, text }
  const source = typeof raw === 'string' ? raw : text
  return { code: leadingCode(source), info, text: source }
}

export function apiErrorCode(error: unknown): string | undefined {
  return inspect(error).code
}

function refusalCode(error: unknown): string | undefined {
  const { code, info } = inspect(error)
  return code ?? (typeof info.code === 'string' ? info.code : undefined)
}

export function statusMessage(status: number): string {
  if (status === 401) return 'Your session has expired. Sign in again and retry.'
  if (status === 403) return 'You do not have permission to do that. Ask the owner or an admin.'
  if (status === 404) return 'That no longer exists. Reload the page to see what is current.'
  if (status === 409)
    return 'That conflicts with the current state of the app. Reload the page and try again.'
  if (status === 413) return 'That is too large for the server to accept.'
  if (status === 429) return 'Too many requests in a short time. Wait a moment and try again.'
  if (status >= 500) return `Something went wrong on the server. ${RELOAD}`
  return 'The server did not accept that. Check what you entered and try again.'
}

const NETWORK_FAILURE = `Could not reach the server. Check your connection. ${RELOAD}`

function refusedTitleHint(detail: unknown): unknown {
  if (!detail || typeof detail !== 'object') return undefined
  const { kind, hint } = detail as Info
  return kind === 'invalid_title' ? hint : undefined
}

export function validationMessage(source: unknown): string | undefined {
  const value = source instanceof ApiError ? source.detail : source
  const detail = Array.isArray(value) ? value : (rawDetail(value) ?? value)
  const first: unknown = Array.isArray(detail) ? detail[0] : undefined
  const msg =
    first && typeof first === 'object' ? (first as { msg?: unknown }).msg : refusedTitleHint(detail)
  if (typeof msg !== 'string') return undefined
  return sentence(msg) || undefined
}

export function humanError(error: unknown): string {
  if (!(error instanceof Error)) return `Something went wrong. ${RELOAD}`
  if (!(error instanceof ApiError)) {
    if (error instanceof TypeError) return NETWORK_FAILURE
    return CODE_SHAPE.test(error.message) ? `Something went wrong. ${RELOAD}` : error.message
  }
  const { code, info, text } = inspect(error)
  const named = refusalCode(error)
  if (named) {
    const known = MESSAGES[named]
    if (known) return typeof known === 'function' ? known(info) : known
  }
  if (text.startsWith('idle_timeout_s must be between'))
    return MESSAGES.idle_timeout_range as string
  const validation = validationMessage(error)
  if (validation) return validation
  if (!code && text && !text.startsWith('HTTP ') && !text.startsWith('{') && /\s/.test(text))
    return text
  if (typeof info.hint === 'string' && info.hint) return info.hint
  return statusMessage(error.status)
}

const RELOAD_SUFFIX = ` ${RELOAD}`

export function loadFailureReason(error: unknown): string {
  const text = humanError(error)
  const reason = text.endsWith(RELOAD_SUFFIX) ? text.slice(0, -RELOAD_SUFFIX.length) : text
  return reason.charAt(0).toUpperCase() + reason.slice(1)
}

export function isNotFoundError(error: unknown): boolean {
  return error instanceof ApiError && error.status === 404
}

export function isForbiddenError(error: unknown): boolean {
  return error instanceof ApiError && error.status === 403
}

export interface PlacedErrors {
  at: (field: string) => string | undefined
  rest: string | undefined
}

export function placeErrors(
  error: unknown,
  fields: Readonly<Record<string, readonly string[]>>,
): PlacedErrors {
  if (!error) return { at: () => undefined, rest: undefined }
  const listed = error instanceof ApiError ? error.fieldErrors : []
  const code = refusalCode(error)
  const coded = Object.keys(fields).find(
    (field) => code !== undefined && fields[field]?.includes(code),
  )
  const at = (field: string): string | undefined => {
    if (coded === field) return humanError(error)
    const messages = listed
      .filter((item) => item.field === field)
      .flatMap((item) => validationMessage([{ msg: item.message }]) ?? [])
    return messages.length > 0 ? messages.join(' ') : undefined
  }
  const placed =
    (coded !== undefined || listed.length > 0) &&
    listed.every((item) => Object.hasOwn(fields, item.field))
  return { at, rest: placed ? undefined : humanError(error) }
}

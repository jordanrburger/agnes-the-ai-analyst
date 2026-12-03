import type { ApiClient } from '../../api/client'
import { ApiError, unwrap } from '../../api/errors'
import { humanError, placeErrors, type PlacedErrors } from '../../api/errorMessages'
import type { components } from '../../api/schema'

export type IssueConnector = components['schemas']['IssueConnectorResponse']
export type ConnectorWithToken = components['schemas']['IssueConnectorWithToken']
type CreateRequest = components['schemas']['CreateIssueConnectorRequest']
type UpdateRequest = components['schemas']['UpdateIssueConnectorRequest']

export type NewConnector = Omit<CreateRequest, 'filing_cap_per_min' | 'comment_cap_per_min'>
export type ConnectorChanges = Omit<UpdateRequest, 'resume_filing'>

export const CONNECTORS_KEY = ['admin-issue-connectors'] as const

const path = (id: string) => ({ params: { path: { connector_id: id } } })

export function issueConnectorsApi(api: ApiClient) {
  return {
    list: () => unwrap(api.GET('/api/admin/issue-connectors')).then((page) => page.data),
    create: (body: NewConnector) =>
      unwrap(api.POST('/api/admin/issue-connectors', { body: body as CreateRequest })),
    update: (id: string, changes: ConnectorChanges) =>
      unwrap(
        api.PATCH('/api/admin/issue-connectors/{connector_id}', {
          ...path(id),
          body: { ...changes, resume_filing: false },
        }),
      ),
    resumeFiling: (id: string) =>
      unwrap(
        api.PATCH('/api/admin/issue-connectors/{connector_id}', {
          ...path(id),
          body: { resume_filing: true },
        }),
      ),
    rotate: (id: string, expiresInDays: number | null) =>
      unwrap(
        api.POST('/api/admin/issue-connectors/{connector_id}/token', {
          ...path(id),
          body: expiresInDays === null ? {} : { expires_in_days: expiresInDays },
        }),
      ),
    resync: (id: string) =>
      unwrap(api.POST('/api/admin/issue-connectors/{connector_id}/resync', path(id))),
  }
}

const FIELD_OF: Record<string, string> = {
  name_taken: 'name',
  invalid_domain: 'domains',
  answers_first_taken: 'answers_first',
}

function refusal(error: unknown): { code: string; message: string } | undefined {
  if (!(error instanceof ApiError)) return undefined
  const detail = error.detail
  if (!detail || typeof detail !== 'object') return undefined
  const { error: code, message } = detail as { error?: unknown; message?: unknown }
  const known =
    typeof code === 'string' &&
    (Object.hasOwn(FIELD_OF, code) || code === 'service_account_inactive')
  if (!known || typeof message !== 'string') return undefined
  return { code, message: clientText(code, message) }
}

function clientText(code: string, message: string): string {
  if (code === 'name_taken') return 'Another Issue Connector already has this name. Pick another.'
  if (code === 'invalid_domain') return message.replace(/^(['"])(.*?)\1/, '“$2”')
  return message
}

export function connectorProblems(error: unknown): PlacedErrors {
  const own = refusal(error)
  if (!own) return placeErrors(error, {})
  const field = FIELD_OF[own.code]
  return field
    ? { at: (name) => (name === field ? own.message : undefined), rest: undefined }
    : { at: () => undefined, rest: own.message }
}

export function connectorErrorText(error: unknown): string {
  return refusal(error)?.message ?? humanError(error)
}

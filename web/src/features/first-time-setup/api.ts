import type { ApiClient } from '../../api/client'
import { ApiError, unwrap } from '../../api/errors'
import type { components } from '../../api/schema'
import { codeOf, messageOf } from '../admin-server-config/api'

export type DataSource = 'keboola' | 'bigquery'

export interface SourceSettings {
  dataSource: DataSource
  keboolaUrl: string
  keboolaToken: string
  bigqueryProject: string
  bigqueryLocation: string
}

/** The server asks to confirm a data-source change; resend with `flag` set. */
export class ConfirmationRequired extends Error {
  constructor(
    readonly flag: 'confirm_connection_change' | 'confirm_widen',
    message: string,
  ) {
    super(message)
    this.name = 'ConfirmationRequired'
  }
}

/** The bootstrap token is no longer accepted; the wizard has to start over. */
export class SetupSessionExpired extends Error {
  constructor() {
    super('Your setup session expired. Reload the page and start over.')
    this.name = 'SetupSessionExpired'
  }
}

const CONFIRMATION_FLAGS: Record<string, ConfirmationRequired['flag']> = {
  connection_change_affects_registrations: 'confirm_connection_change',
  enforcement_mode_would_widen: 'confirm_widen',
}

function bearer(token: string) {
  return { Authorization: `Bearer ${token}` }
}

function rethrow(err: unknown): never {
  if (err instanceof ApiError) {
    if (err.status === 401) throw new SetupSessionExpired()
    const flag = err.status === 409 ? CONFIRMATION_FLAGS[codeOf(err.detail) ?? ''] : undefined
    const message = messageOf(err.detail, err.message)
    if (flag) throw new ConfirmationRequired(flag, message)
    throw new Error(message, { cause: err })
  }
  throw err
}

function configureBody(
  source: SourceSettings,
  confirmations: readonly string[],
): components['schemas']['ConfigureRequest'] {
  const confirm = {
    confirm_connection_change: confirmations.includes('confirm_connection_change'),
    confirm_widen: confirmations.includes('confirm_widen'),
  }
  return source.dataSource === 'keboola'
    ? {
        data_source: 'keboola',
        keboola_url: source.keboolaUrl.trim(),
        keboola_token: source.keboolaToken.trim(),
        ...confirm,
      }
    : {
        data_source: 'bigquery',
        bigquery_project: source.bigqueryProject.trim(),
        bigquery_location: source.bigqueryLocation.trim(),
        ...confirm,
      }
}

/**
 * The three calls the first-time setup wizard makes.
 *
 * - `createAdmin` mints the first admin and returns its bearer token.
 * - The other two authenticate with that token; the browser has no session yet.
 */
export function firstTimeSetupApi(api: ApiClient) {
  return {
    createAdmin: async (email: string, password: string): Promise<string> => {
      try {
        const created = await unwrap(
          api.POST('/auth/bootstrap', { body: { email: email.trim(), name: '', password } }),
        )
        return created.access_token
      } catch (err) {
        rethrow(err)
      }
    },
    configure: async (
      token: string,
      source: SourceSettings,
      confirmations: readonly string[] = [],
    ): Promise<void> => {
      try {
        await unwrap(
          api.POST('/api/admin/configure', {
            body: configureBody(source, confirmations),
            headers: bearer(token),
          }),
        )
      } catch (err) {
        rethrow(err)
      }
    },
    startSync: async (token: string): Promise<void> => {
      try {
        await unwrap(api.POST('/api/sync/trigger', { headers: bearer(token) }))
      } catch (err) {
        rethrow(err)
      }
    },
  }
}

export type FirstTimeSetupApi = ReturnType<typeof firstTimeSetupApi>

import type { ApiClient } from '../../api/client'
import { ApiError, unwrap } from '../../api/errors'
import { humanError } from '../../api/errorMessages'
import type { components } from '../../api/schema'

export type AdminAppRow = components['schemas']['AdminAppRow']
export type TransferResult = components['schemas']['TransferResponse']
export type GcResult = components['schemas']['GcResponse']

export const APPS_KEY = ['admin-data-apps'] as const

export function adminAppsApi(api: ApiClient) {
  return {
    list: async (): Promise<AdminAppRow[]> => {
      const page = await unwrap(api.GET('/api/admin/data-apps/usage', {}))
      return page.apps
    },
    transfer: (slug: string, to: string, confirmOwnerDataAccess: boolean) =>
      unwrap(
        api.POST('/api/admin/data-apps/{slug}/transfer-ownership', {
          params: { path: { slug } },
          body: { to, confirm_owner_data_access: confirmOwnerDataAccess },
        }),
      ),
    collect: (idleDays: number, dryRun: boolean, slugs?: string[], deleteTables = false) =>
      unwrap(
        api.POST('/api/admin/data-apps/gc', {
          body: {
            idle_days: idleDays,
            dry_run: dryRun,
            confirm: !dryRun,
            slugs: slugs ?? null,
            delete_tables: deleteTables,
            trash: false,
          },
        }),
      ),
    trash: (slug: string) =>
      unwrap(api.POST('/api/data-apps/{slug}/trash', { params: { path: { slug } } })),
    restore: (slug: string) =>
      unwrap(api.POST('/api/data-apps/{slug}/restore', { params: { path: { slug } } })),
    remove: (slug: string, deleteTables: boolean) =>
      unwrap(
        api.DELETE('/api/data-apps/{slug}', {
          params: { path: { slug }, query: { delete_tables: deleteTables } },
        }),
      ),
  }
}

export function readableError(error: unknown): string {
  if (error instanceof ApiError && error.detail && typeof error.detail === 'object') {
    const { message, error: code } = error.detail as { message?: unknown; error?: unknown }
    if (typeof message === 'string' && message !== '') return message
    if (code === 'unknown_user') return 'No user with that email exists on this instance.'
  }
  if (error instanceof ApiError && error.detail === 'already_owner') {
    return 'That person already owns this app.'
  }
  if (error instanceof ApiError && error.detail === 'credential_revocation_failed') {
    return 'The transfer did not finish: an app credential could not be revoked. The app may be stopped. Try the transfer again.'
  }
  if (error instanceof ApiError && error.detail === 'linked_app_has_no_owner_to_transfer') {
    return 'A linked app has no owner to transfer.'
  }
  return humanError(error)
}

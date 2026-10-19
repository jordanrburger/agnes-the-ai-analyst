import type { adminTablesApi } from './api'
import { registryName, type PickedTable, type RegisterForm } from './RegisterPanel'

type Client = ReturnType<typeof adminTablesApi>

export interface RegisterOutcome {
  tables: PickedTable[]
  registered: string[]
  failed: { table: PickedTable | undefined; reason: unknown }[]
  syncError: unknown
}

export function errorText(error: unknown): string {
  return error instanceof Error ? error.message : 'Request failed.'
}

export async function registerPicked(
  client: Client,
  form: RegisterForm,
  { sync = true }: { sync?: boolean } = {},
): Promise<RegisterOutcome> {
  const { tables } = form
  const results = await Promise.allSettled(
    tables.map((t) =>
      client.register({
        name: registryName(t.table),
        source_type: 'keboola',
        bucket: t.bucket,
        source_table: t.table,
        connection_id: form.connectionId,
        query_mode: 'local',
        sync_strategy: 'full_refresh',
        server_only: false,
        profile_after_sync: true,
        defer_rebuild: false,
        ...(form.folder ? { folder: form.folder } : {}),
        ...(form.description ? { description: form.description } : {}),
      }),
    ),
  )
  const registered = results.flatMap((r) => (r.status === 'fulfilled' ? [r.value.id] : []))
  const syncError =
    sync && registered.length > 0
      ? await client.sync(registered).then(
          () => null,
          (error: unknown) => error,
        )
      : null
  const failed = results.flatMap((r, i) =>
    r.status === 'rejected' ? [{ table: tables[i], reason: r.reason as unknown }] : [],
  )
  return { tables, registered, failed, syncError }
}

export function registerMessage({ tables, failed, syncError }: RegisterOutcome): {
  text: string
  tone: 'success' | 'error'
} {
  const done = tables.length - failed.length
  if (failed.length === 0) {
    return {
      text: syncError
        ? `Registered ${done === 1 ? `“${tables[0]?.table ?? ''}”` : `${done} tables`}, but the first sync could not start: ${errorText(syncError)} Select ${done === 1 ? 'it' : 'them'} and choose Sync now.`
        : done === 1
          ? `Registered “${tables[0]?.table ?? ''}”. Its first sync has started.`
          : `Registered ${done} tables. Their first sync has started.`,
      tone: syncError ? 'error' : 'success',
    }
  }
  const first = failed[0]
  return {
    text:
      tables.length === 1
        ? `Could not register “${first?.table?.table ?? ''}”: ${errorText(first?.reason)} Check the table still exists in Keboola, then try again.`
        : `${failed.length} of ${tables.length} tables could not be registered: ${errorText(first?.reason)} ${done > 0 ? (syncError ? `The rest were registered, but their first sync could not start: ${errorText(syncError)} Select them and choose Sync now. ` : 'The rest were registered and their first sync has started. ') : ''}Untick the ones already listed and try again.`,
    tone: 'error',
  }
}

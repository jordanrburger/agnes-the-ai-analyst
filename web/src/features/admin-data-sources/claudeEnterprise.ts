import { ApiError } from '../../api/errors'
import type { adminDataSourcesApi } from './api'
import type { RegisterTableBody, RegistryRow } from './types'

type Client = ReturnType<typeof adminDataSourcesApi>

export const CE_SOURCE_TYPE = 'claude_enterprise'
export const CE_SCHEDULE = 'daily 05:00'
export const CE_PACKAGE = {
  name: 'Claude Enterprise usage',
  slug: 'claude-enterprise-usage',
  description:
    'Claude Enterprise token usage and activity per person. Each person sees only their own rows; admins see all.',
}
export const CE_POLICY_NOTE =
  'Each person reads only the rows with their own email. Admins read every row.'

export const CE_TABLES = [
  {
    name: 'claude_enterprise_usage_daily',
    source: 'usage_daily',
    summary: 'Tokens per day, person, product and model',
  },
  {
    name: 'claude_enterprise_engagement_daily',
    source: 'engagement_daily',
    summary: 'Chat, Claude Code, Cowork and Office activity per person and day',
  },
] as const

export interface CeForm {
  name: string
  apiKey: string
  backfillDays: string
  refreshDays: string
}

export const EMPTY_CE_FORM: CeForm = {
  name: 'claude-enterprise',
  apiKey: '',
  backfillDays: '30',
  refreshDays: '2',
}

const wholeDays = (value: string, min: number, max: number) => {
  const n = Number(value)
  return Number.isInteger(n) && n >= min && n <= max ? n : null
}

export function checkCeForm(form: CeForm, hasKey: boolean): string | null {
  if (!form.name.trim()) return 'Name the connection.'
  if (!hasKey && !form.apiKey.trim()) return 'Paste the Analytics API key.'
  if (wholeDays(form.backfillDays, 1, 365) === null)
    return 'First pull must be a whole number of days from 1 to 365.'
  if (wholeDays(form.refreshDays, 1, 31) === null)
    return 'Re-pull window must be a whole number of days from 1 to 31.'
  return null
}

export const ceConfig = (form: CeForm) => ({
  backfill_days: wholeDays(form.backfillDays, 1, 365) ?? 30,
  refresh_days: wholeDays(form.refreshDays, 1, 31) ?? 2,
})

export const ownRowsPolicy = (table: string) =>
  `SELECT * FROM ${table} WHERE email = lower($user_email)`

export function ceRegisterBody(
  table: (typeof CE_TABLES)[number],
  connectionId: string,
): RegisterTableBody {
  return {
    name: table.name,
    source_type: CE_SOURCE_TYPE,
    source_table: table.source,
    connection_id: connectionId,
    query_mode: 'materialized',
    description: table.summary,
    sync_schedule: CE_SCHEDULE,
    defer_rebuild: false,
    profile_after_sync: false,
    server_only: true,
    sync_strategy: 'full_refresh',
  }
}

const messageOf = (error: unknown) => (error instanceof Error ? error.message : String(error))

const policiesOff = (error: unknown) =>
  error instanceof ApiError &&
  JSON.stringify(error.detail ?? error.message).includes('access_policies_disabled')

export async function connectClaudeEnterprise(client: Client, form: CeForm): Promise<string> {
  const existing = (await client.connections(CE_SOURCE_TYPE)).find((c) => c.is_default)
  const config = ceConfig(form)
  const connection = existing
    ? await client.updateConnection(existing.id, { name: form.name.trim(), config })
    : await client.createDefaultConnection(CE_SOURCE_TYPE, form.name.trim(), config)
  if (form.apiKey.trim()) await client.storeSecret(connection.id, form.apiKey.trim(), 'storage')
  const probe = await client.testConnection(connection.id)
  if (!probe.ok) throw new Error(probe.error ?? probe.detail ?? 'The key could not be verified.')
  return connection.id
}

export interface CeSetup {
  tables: string[]
  secured: string[]
  bundled: string[]
  packageId: string | null
  packageName: string | null
  policiesEnabledNow: boolean
  problems: string[]
  syncError: string | null
}

const SUPER_ADMIN_NEEDED =
  'Row rules are switched off on this instance and only a super admin can switch them on. Switch them on in Instance settings, then run this again.'

export async function provisionClaudeEnterprise(
  client: Client,
  connectionId: string,
  withPackage: boolean,
): Promise<CeSetup> {
  const setup: CeSetup = {
    tables: [],
    secured: [],
    bundled: [],
    packageId: null,
    packageName: null,
    policiesEnabledNow: false,
    problems: [],
    syncError: null,
  }
  const registered: { id: string; name: string; ownRule: boolean }[] = []
  const known = new Map(
    (await client.registry()).map((row) => [
      row.id,
      row as RegistryRow & { source_type?: unknown },
    ]),
  )
  for (const table of CE_TABLES) {
    try {
      const row = known.get(table.name)
      if (row && row.source_type !== CE_SOURCE_TYPE) {
        setup.problems.push(
          `${table.name}: a table with this name already exists and is not a Claude Enterprise table. Rename or unregister it, then run this again.`,
        )
        continue
      }
      const id = row ? table.name : (await client.register(ceRegisterBody(table, connectionId))).id
      setup.tables.push(id)
      registered.push({ id, name: table.name, ownRule: !row?.access_policy_sql })
    } catch (error) {
      setup.problems.push(`${table.name}: ${messageOf(error)}`)
    }
  }

  const setPolicy = async (id: string, table: string) => {
    try {
      await client.setAccessPolicy(id, ownRowsPolicy(table), CE_POLICY_NOTE)
    } catch (error) {
      if (!policiesOff(error)) throw error
      try {
        await client.enableAccessPolicies()
      } catch (enableError) {
        if (enableError instanceof ApiError && enableError.status === 403)
          throw new Error(SUPER_ADMIN_NEEDED, { cause: enableError })
        throw enableError
      }
      setup.policiesEnabledNow = true
      await client.setAccessPolicy(id, ownRowsPolicy(table), CE_POLICY_NOTE)
    }
  }

  const secureAndBundle = async () => {
    const secured: { id: string; name: string }[] = []
    for (const { id, name, ownRule } of registered) {
      if (!ownRule) {
        secured.push({ id, name })
        setup.secured.push(name)
        setup.problems.push(`${name} already has its own row rule, which was kept.`)
        continue
      }
      try {
        await setPolicy(id, name)
        secured.push({ id, name })
        setup.secured.push(name)
      } catch (error) {
        setup.problems.push(`Row rule on ${name}: ${messageOf(error)}`)
      }
    }
    if (secured.length === 0) return

    try {
      const found = (await client.packages()).find((p) => p.name === CE_PACKAGE.name)
      const packageId =
        found?.id ??
        (await client.createPackage(CE_PACKAGE.name, CE_PACKAGE.slug, CE_PACKAGE.description))
      setup.packageId = packageId
      setup.packageName = CE_PACKAGE.name
      for (const { id, name } of secured) {
        try {
          await client.addTable(packageId, id)
          setup.bundled.push(name)
        } catch (error) {
          if (messageOf(error).toLowerCase().includes('already')) setup.bundled.push(name)
          else setup.problems.push(`Adding ${name} to the package: ${messageOf(error)}`)
        }
      }
    } catch (error) {
      setup.problems.push(`Data package: ${messageOf(error)}`)
    }
  }
  if (withPackage) await secureAndBundle()

  try {
    await client.sync(setup.tables)
  } catch (error) {
    setup.syncError = messageOf(error)
  }
  return setup
}

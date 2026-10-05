import type { components } from '../../../api/schema'
import { call, type ApiClient } from './client'

export type WalletReconciliation = components['schemas']['WalletReconciliation']
export type ReconciliationPeriod = WalletReconciliation['period']
export type ReconciliationNow = WalletReconciliation['current']
export type LedgerPage = components['schemas']['LedgerPage']
export type LedgerEntry = components['schemas']['LedgerEntryView']
export type LedgerKind = LedgerEntry['kind']

export interface PeriodBounds {
  since: string
  until: string
}

export const LEDGER_PAGE_SIZE = 50

const RECONCILIATION_PATH = '/api/v1/wallet/finance/reconciliation'
const LEDGER_PATH = '/api/v1/wallet/finance/ledger'

function boundsQuery(period: PeriodBounds) {
  return { since: `${period.since}T00:00:00Z`, until: `${period.until}T00:00:00Z` }
}

export function ledgerCsvUrl(period: PeriodBounds, kind?: LedgerKind): string {
  const params = new URLSearchParams(boundsQuery(period))
  if (kind) params.set('kind', kind)
  params.set('format', 'csv')
  return `${LEDGER_PATH}?${params.toString()}`
}

export const reconciliationKeys = {
  all: ['wallet', 'reconciliation'] as const,
  get: (period: PeriodBounds) => ['wallet', 'reconciliation', period] as const,
  ledger: (period: PeriodBounds, kind?: LedgerKind) =>
    ['wallet', 'reconciliation', 'ledger', period, kind ?? 'all'] as const,
}

export function reconciliationApi(api: ApiClient) {
  return {
    get: (period: PeriodBounds): Promise<WalletReconciliation> =>
      call(api.GET(RECONCILIATION_PATH, { params: { query: boundsQuery(period) } })),
    ledger: (period: PeriodBounds, kind?: LedgerKind, cursor?: string): Promise<LedgerPage> =>
      call(
        api.GET(LEDGER_PATH, {
          params: {
            query: {
              ...boundsQuery(period),
              limit: LEDGER_PAGE_SIZE,
              ...(kind ? { kind } : {}),
              ...(cursor ? { cursor } : {}),
            },
          },
        }),
      ),
  }
}

export type ReconciliationApi = ReturnType<typeof reconciliationApi>

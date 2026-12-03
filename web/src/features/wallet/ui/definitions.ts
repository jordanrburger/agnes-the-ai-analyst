export type MetricId =
  | 'balance'
  | 'available'
  | 'pending'
  | 'signed_pending'
  | 'settled_today'
  | 'settled_month'
  | 'reconciliation'
  | 'mandate_remaining'
  | 'allowance_used'

export type MetricBasis = 'reservation' | 'chain' | 'live' | 'ledger'

export interface MetricDefinition {
  label: string
  definition: string
  basis: MetricBasis
  anchor: string
}

export const basisText = (brand: string): Record<MetricBasis, string> => ({
  reservation: 'Dated by when the purchase was reserved, UTC.',
  chain: 'Dated by the block that moved the money, UTC.',
  live: 'Read from the chain at the time shown.',
  ledger: `Computed now from ${brand}'s ledger.`,
})

export const METRIC_DEFINITIONS: Record<MetricId, MetricDefinition> = {
  balance: {
    label: 'Chain balance',
    definition:
      'The USDC the chain reports for the wallet address at the time shown. Unknown when the chain cannot be read.',
    basis: 'live',
    anchor: 'chain-balance',
  },
  available: {
    label: 'Available to spend',
    definition:
      'Ledger balance minus Pending Purchases. Unknown until the ledger has an entry; limits may still allow less.',
    basis: 'ledger',
    anchor: 'available-to-spend',
  },
  pending: {
    label: 'Pending Purchases',
    definition:
      'Purchases reserved or signed but neither settled nor released. Their money is held back from what is available.',
    basis: 'ledger',
    anchor: 'pending-purchases',
  },
  signed_pending: {
    label: 'Signed, not settled',
    definition:
      'The part of Pending Purchases already signed. These can still settle after a freeze, block or revocation.',
    basis: 'ledger',
    anchor: 'signed-not-settled',
  },
  settled_today: {
    label: 'Settled today',
    definition: 'Settled purchases reserved today, UTC. A day without purchases is a real zero.',
    basis: 'reservation',
    anchor: 'settled-today',
  },
  settled_month: {
    label: 'Settled this month',
    definition: 'Settled purchases reserved this calendar month, UTC.',
    basis: 'reservation',
    anchor: 'settled-this-month',
  },
  reconciliation: {
    label: 'Wallet Reconciliation',
    definition:
      'Opening balance plus deposits, minus settled and unexplained outflows, plus or minus adjustments, gives the closing balance, compared with the balance the chain reports.',
    basis: 'chain',
    anchor: 'wallet-reconciliation',
  },
  mandate_remaining: {
    label: 'Mandate remaining',
    definition:
      'What the Spending Mandate still allows in its window. Not guaranteed: the allowance, merchant limits and wallet balance can stop a purchase first.',
    basis: 'reservation',
    anchor: 'mandate-remaining',
  },
  allowance_used: {
    label: 'Allowance used',
    definition:
      'Settled and pending purchases counted against the Spending Allowance for the day and the month, UTC.',
    basis: 'reservation',
    anchor: 'allowance-used',
  },
}

export const DOCUMENTATION_PATH = '/documentation/agent-wallet'

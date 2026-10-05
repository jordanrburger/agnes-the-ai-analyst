export interface NoticeKindText {
  label: string
  description: string
}

export const NOTICE_KINDS: Record<string, NoticeKindText> = {
  'purchase.unresolved': {
    label: 'Unresolved purchase',
    description: 'A signed Wallet Purchase has not settled on chain within the expected time.',
  },
  'purchase.canceled': {
    label: 'Canceled authorization',
    description:
      'A payment authorization was canceled on chain. Agnes never cancels, so review who holds the wallet key.',
  },
  'wallet.topup': {
    label: 'Top-up',
    description: 'USDC arrived in the Agent Wallet.',
  },
  'wallet.outflow_unexplained': {
    label: 'Unexplained outflow',
    description: 'USDC left the Agent Wallet without a matching Wallet Purchase.',
  },
  'wallet.low_balance': {
    label: 'Low balance',
    description: 'The chain balance fell below the warning threshold set for this instance.',
  },
  'wallet.scan_halted': {
    label: 'Reconciliation halted',
    description:
      'Reconciliation stopped. New Wallet Purchases are refused until someone resumes it.',
  },
  'wallet.rpc_mismatch': {
    label: 'RPC network mismatch',
    description:
      'The configured RPC answers for a different chain, so the wallet is neither reconciled nor able to sign.',
  },
  'allowance.80': {
    label: 'Allowance 80% used',
    description: 'A person has committed 80% of their Spending Allowance for the current window.',
  },
  'allowance.100': {
    label: 'Allowance used up',
    description: 'A person has committed all of their Spending Allowance for the current window.',
  },
  'merchant.new': {
    label: 'New merchant paid',
    description:
      'An agent paid a Merchant for the first time. Standard limits apply until you set merchant limits or block it.',
  },
}

export const NOTICE_KIND_IDS = Object.keys(NOTICE_KINDS)

export function noticeKindText(kind: string, title: string): NoticeKindText {
  return NOTICE_KINDS[kind] ?? { label: title, description: 'An Agent Wallet event was recorded.' }
}

export const SEVERITY_TEXT: Record<string, string> = {
  urgent: 'Urgent',
  warning: 'Warning',
  info: 'Info',
}

export const RELATED_TEXT: Record<string, string> = {
  purchase: 'Purchase',
  merchant: 'Merchant',
  person: 'Person',
  mandate: 'Mandate',
  access: 'Purchased access',
}

import type { Merchant } from '../api/merchants'
import { RowMenu, type RowMenuItem } from '../ui'
import { purchasesHref } from './search'
import { merchantName, merchantStatus } from './status'

export type MerchantAction = 'limits' | 'block' | 'unblock' | 'standard'

export const MERCHANT_ACTION_LABEL: Record<MerchantAction, string> = {
  limits: 'Set merchant limits',
  standard: 'Back to standard limits',
  block: 'Block',
  unblock: 'Unblock',
}

export function merchantActions(m: Merchant, canControl: boolean): MerchantAction[] {
  if (!canControl) return []
  const status = merchantStatus(m)
  if (status === 'blocked') return ['unblock']
  if (status === 'promoted') return ['limits', 'standard', 'block']
  return ['limits', 'block']
}

export interface MerchantMenuProps {
  merchant: Merchant
  canControl: boolean
  pending: boolean
  onAction: (action: MerchantAction) => void
}

export function MerchantMenu({ merchant, canControl, pending, onAction }: MerchantMenuProps) {
  const href = purchasesHref(merchant.id)
  const items: RowMenuItem[] = [
    ...merchantActions(merchant, canControl).map((action) => ({
      label: MERCHANT_ACTION_LABEL[action],
      pending,
      onSelect: () => onAction(action),
    })),
    ...(href
      ? [
          {
            label: 'View purchases',
            href,
          },
        ]
      : []),
  ]
  return <RowMenu label={`Actions for ${merchantName(merchant)}`} items={items} />
}

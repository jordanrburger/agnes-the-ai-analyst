import { useRouter } from '@tanstack/react-router'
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
  disabled: boolean
  onAction: (action: MerchantAction) => void
}

export function MerchantMenu({ merchant, canControl, disabled, onAction }: MerchantMenuProps) {
  const router = useRouter()
  const href = purchasesHref(merchant.id)
  const items: RowMenuItem[] = [
    ...merchantActions(merchant, canControl).map((action) => ({
      key: action,
      label: MERCHANT_ACTION_LABEL[action],
      disabled,
      onSelect: () => onAction(action),
    })),
    ...(href
      ? [
          {
            key: 'purchases',
            label: 'View purchases',
            onSelect: () => void router.navigate({ href }),
          },
        ]
      : []),
  ]
  return <RowMenu label={`Actions for ${merchantName(merchant)}`} items={items} />
}

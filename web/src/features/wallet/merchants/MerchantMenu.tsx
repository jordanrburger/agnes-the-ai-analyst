import { Button, DropdownMenu } from '@keboola/design'
import { useRouter } from '@tanstack/react-router'
import type { Merchant } from '../api/merchants'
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
  const actions = merchantActions(merchant, canControl)
  const href = purchasesHref(merchant.id)
  return (
    <DropdownMenu modal={false}>
      <DropdownMenu.Trigger asChild>
        <Button
          type="button"
          size="small"
          variant="outline"
          aria-label={`Actions for ${merchantName(merchant)}`}
        >
          Actions
        </Button>
      </DropdownMenu.Trigger>
      <DropdownMenu.Content align="end">
        {actions.map((action) => (
          <DropdownMenu.Item key={action} disabled={disabled} onSelect={() => onAction(action)}>
            {MERCHANT_ACTION_LABEL[action]}
          </DropdownMenu.Item>
        ))}
        {href && (
          <DropdownMenu.Item onSelect={() => void router.navigate({ href })}>
            View purchases
          </DropdownMenu.Item>
        )}
      </DropdownMenu.Content>
    </DropdownMenu>
  )
}

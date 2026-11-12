import { AppLink } from '../../../patterns/AppLink'
import { FactList } from '../../../patterns'
import { SectionCard } from '../../../patterns/SectionCard'
import type { WalletOverview } from '../api/overview'

const MANAGER_TEXT =
  'Reads and exports every record and uses every control: freeze the wallet, freeze an allowance, revoke a Spending Mandate, set merchant limits and resume reconciliation.'

const READER_TEXT = 'Reads and exports every record. Sees no controls and cannot change anything.'

export function AccessSettings({ overview }: { overview: WalletOverview }) {
  return (
    <SectionCard id="access" title="Who has access">
      <div className="tw:flex tw:flex-col tw:gap-3">
        <p className="tw:m-0">Finance Readers can read and export; grant it in Access.</p>
        <FactList
          facts={[
            { label: 'Agent Wallet', value: MANAGER_TEXT },
            { label: 'Agent Wallet finance reader', value: READER_TEXT },
            {
              label: 'You',
              value: overview.can_control
                ? 'You can read, export and use controls.'
                : 'You can read and export, but not use controls.',
            },
          ]}
        />
        <p className="tw:m-0">
          Admins grant either item to a group on the Agent Wallet resource.{' '}
          <AppLink href="/admin/access">Open Access</AppLink>
        </p>
      </div>
    </SectionCard>
  )
}

import { Button } from '@keboola/design'
import { useMutation } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import { useCallback, useMemo, useState } from 'react'
import { FactList, Note } from '../../../patterns'
import { SectionCard } from '../../../patterns/SectionCard'
import { controlsApi, type WalletControlResult } from '../api/controls'
import type { WalletOverview } from '../api/overview'
import { errorText } from '../format'
import { reasonText } from '../reconciliation/text'
import { ControlResultDialog, walletControlState } from '../shell/ControlResultDialog'
import { WalletStatus } from '../shell/StatusBadge'
import { useWalletApi } from '../shell/useWalletOverview'
import { freshnessText } from '../shell/WalletStatusLine'
import { useInvalidateWallet, useWalletExposure } from '../shell/WalletHeaderActions'
import { networkLabel } from '../shell/network'
import { ContainmentDialog, money, utcText } from '../ui'
import { formatNumber } from '../../../patterns/numberFormat'
import { useBrand } from '../../../brand'

type Status = WalletOverview['reconciliation']['status']

const STATUS_TEXT: Record<Status, string> = {
  current: 'Current',
  delayed: 'Delayed',
  halted: 'Halted',
}

const explanation = (brand: string) =>
  `Reconciliation compares the ledger with the chain. ${brand} reads every new block that touches the wallet address and records deposits and outflows.`

const HALTED_EFFECT =
  'New Wallet Purchases are refused until someone checks the chain and resumes reconciliation. The next run checks the chain again and halts again if it still disagrees.'

function chainBalance(chain: WalletOverview['chain']): string {
  if (chain.balance_usd === null)
    return chain.error ? `Unknown (${reasonText(chain.error)})` : 'Unknown'
  const at = chain.observed_at ? utcText(chain.observed_at) : null
  return at ? `${money(chain.balance_usd)} (observed ${at})` : money(chain.balance_usd)
}

function ResumeForm({ network }: { network: string }) {
  const api = useWalletApi()
  const client = useMemo(() => controlsApi(api), [api])
  const invalidate = useInvalidateWallet()
  const [open, setOpen] = useState(false)
  const [result, setResult] = useState<WalletControlResult | null>(null)
  const exposure = useWalletExposure(open)
  const resume = useMutation({
    meta: { success: { inPlace: true }, errorShownInline: true },
    mutationFn: (text: string) => client.resumeScan(text),
    onSuccess: (data) => {
      setOpen(false)
      setResult(data)
      return invalidate()
    },
  })
  const cancel = useCallback(() => {
    setOpen(false)
    resume.reset()
  }, [resume])
  const close = useCallback(() => setResult(null), [])
  return (
    <div className="tw:flex tw:flex-col tw:gap-2">
      <span>
        <Button
          type="button"
          variant="primary"
          onClick={() => {
            resume.reset()
            setOpen(true)
          }}
        >
          Resume reconciliation
        </Button>
      </span>
      {open && (
        <ContainmentDialog
          open
          control="resume_reconciliation"
          scopeLabel={`The Agent Wallet on ${networkLabel(network)}`}
          exposure={exposure.data}
          exposureError={exposure.isError ? errorText(exposure.error) : null}
          reasonRequired
          busy={resume.isPending}
          error={resume.isError ? errorText(resume.error) : null}
          onCancel={cancel}
          onConfirm={(reason) => resume.mutate(reason)}
        />
      )}
      {result && (
        <ControlResultDialog
          title="Reconciliation resumed"
          before={walletControlState(result.before)}
          after={walletControlState(result.after)}
          exposureBefore={result.exposure_before}
          exposure={result.exposure}
          afterIsCurrent={result.after_is_current}
          onClose={close}
        />
      )}
    </div>
  )
}

export function ReconciliationSettings({ overview }: { overview: WalletOverview }) {
  const brand = useBrand()
  const reconciliation = overview.reconciliation
  const halted = reconciliation.status === 'halted'
  return (
    <SectionCard id="reconciliation" title="Reconciliation">
      <div className="tw:flex tw:flex-col tw:gap-3">
        <p className="tw:m-0">{explanation(brand.full)}</p>
        <FactList
          facts={[
            {
              label: 'Status',
              value: (
                <WalletStatus
                  value={reconciliation.status}
                  label={STATUS_TEXT[reconciliation.status]}
                />
              ),
            },
            {
              label: 'Freshness',
              value: freshnessText(reconciliation),
            },
            {
              label: 'Last checked',
              value: reconciliation.checked_at ? utcText(reconciliation.checked_at) : 'Never',
            },
            {
              label: 'Reconciled through block',
              value:
                reconciliation.cursor_block === null
                  ? 'Unknown'
                  : formatNumber(reconciliation.cursor_block),
            },
            { label: 'Balance on chain', value: chainBalance(overview.chain) },
            ...(halted
              ? [
                  {
                    label: 'Halted because',
                    value: reconciliation.halted_reason
                      ? reasonText(reconciliation.halted_reason)
                      : 'No reason was recorded',
                    tone: 'warn' as const,
                  },
                ]
              : []),
          ]}
        />
        {halted && (
          <Note tone="warn">
            <div className="tw:flex tw:flex-col tw:gap-2">
              <span>{HALTED_EFFECT}</span>
              {overview.can_control ? (
                <ResumeForm network={overview.network} />
              ) : (
                <span>Someone who manages the Agent Wallet must resume reconciliation.</span>
              )}
            </div>
          </Note>
        )}
        <p className="tw:m-0">
          <Link to="/wallet/reconciliation">Open the reconciliation view</Link> for the ledger, the
          period statement and the unreconciled difference.
        </p>
      </div>
    </SectionCard>
  )
}

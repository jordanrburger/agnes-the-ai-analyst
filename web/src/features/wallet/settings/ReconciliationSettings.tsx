import { Badge, Button, Textarea } from '@keboola/design'
import { useMutation } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import { useCallback, useId, useMemo, useState } from 'react'
import { FactList, Note } from '../../../patterns'
import { SectionCard } from '../../../patterns/SectionCard'
import { controlsApi, type WalletControlResult } from '../api/controls'
import type { WalletOverview } from '../api/overview'
import { errorText } from '../format'
import { reasonText } from '../reconciliation/text'
import { ControlResultDialog, walletControlState } from '../shell/ControlResultDialog'
import { useWalletApi } from '../shell/useWalletOverview'
import { freshnessText } from '../shell/WalletStatusLine'
import { useInvalidateWallet } from '../shell/WalletHeaderActions'
import { money, REASON_MAX, utcText } from '../ui'

type Status = WalletOverview['reconciliation']['status']

const STATUS_TEXT: Record<Status, string> = {
  current: 'Current',
  delayed: 'Delayed',
  halted: 'Halted',
}

const STATUS_COLOR: Record<Status, 'green-inverse' | 'amber-inverse' | 'red'> = {
  current: 'green-inverse',
  delayed: 'amber-inverse',
  halted: 'red',
}

const EXPLANATION =
  'Reconciliation compares the ledger with the chain. Agnes reads every new block that touches the wallet address and records deposits and outflows.'

const HALTED_EFFECT =
  'New Wallet Purchases are refused until someone checks the chain and resumes reconciliation. The next run checks the chain again and halts again if it still disagrees.'

function chainBalance(chain: WalletOverview['chain']): string {
  if (chain.balance_usd === null)
    return chain.error ? `Unknown (${reasonText(chain.error)})` : 'Unknown'
  const at = chain.observed_at ? utcText(chain.observed_at) : null
  return at ? `${money(chain.balance_usd)} (observed ${at})` : money(chain.balance_usd)
}

function ResumeForm() {
  const api = useWalletApi()
  const client = useMemo(() => controlsApi(api), [api])
  const invalidate = useInvalidateWallet()
  const reasonId = useId()
  const [reason, setReason] = useState('')
  const [result, setResult] = useState<WalletControlResult | null>(null)
  const resume = useMutation({
    mutationFn: (text: string) => client.resumeScan(text),
    onSuccess: (data) => {
      setResult(data)
      setReason('')
      return invalidate()
    },
  })
  const close = useCallback(() => setResult(null), [])
  const tooLong = reason.trim().length > REASON_MAX
  return (
    <div className="tw:flex tw:flex-col tw:gap-2">
      <label htmlFor={reasonId}>Reason (optional)</label>
      <Textarea
        id={reasonId}
        value={reason}
        onValueChange={setReason}
        minRows={2}
        state={tooLong ? 'error' : 'default'}
        aria-invalid={tooLong}
      />
      {tooLong && <span role="alert">{`The reason is longer than ${REASON_MAX} characters.`}</span>}
      <span className="tw:flex tw:flex-wrap tw:items-center tw:gap-2">
        <Button
          type="button"
          variant="primary"
          disabled={resume.isPending || tooLong}
          onClick={() => resume.mutate(reason)}
        >
          {resume.isPending ? 'Resuming…' : 'Resume reconciliation'}
        </Button>
        {resume.isError && <span role="alert">{errorText(resume.error)}</span>}
      </span>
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
  const reconciliation = overview.reconciliation
  const halted = reconciliation.status === 'halted'
  return (
    <SectionCard id="reconciliation" title="Reconciliation">
      <div className="tw:flex tw:flex-col tw:gap-3">
        <p className="tw:m-0">{EXPLANATION}</p>
        <FactList
          facts={[
            {
              label: 'Status',
              value: (
                <Badge color={STATUS_COLOR[reconciliation.status]}>
                  {STATUS_TEXT[reconciliation.status]}
                </Badge>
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
                  : reconciliation.cursor_block.toLocaleString('en-US'),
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
                <ResumeForm />
              ) : (
                <span>Someone who manages the Agent Wallet must resume reconciliation.</span>
              )}
            </div>
          </Note>
        )}
        <p className="tw:m-0">
          <Link to="/wallet/reconciliation">Open the reconciliation view</Link> for the ledger, the
          period statement and the unexplained difference.
        </p>
      </div>
    </SectionCard>
  )
}

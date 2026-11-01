import type { ReactNode } from 'react'
import { CodeBlock, FactList, Note, Timestamp, type Fact } from '../../patterns'
import { StateBadge } from './columns'
import { staleReason, toleranceText } from './state'
import type { CertifiedQueryDetail } from './types'
import { useSectionSubheadingTag } from '../../patterns/PaneHost'

function checkOutcome(check: NonNullable<CertifiedQueryDetail['check']>): ReactNode {
  if (!check.last_check_at) return 'Not checked yet'
  const outcome =
    check.status === 'ok'
      ? 'Passed'
      : check.status === 'mismatch'
        ? 'Result differs'
        : 'Failed to run'
  return (
    <>
      {outcome} <Timestamp value={check.last_check_at} />
    </>
  )
}

export function SavedCertification({ row }: { row: CertifiedQueryDetail }) {
  const Subheading = useSectionSubheadingTag()
  const { certification, reference } = row
  const facts: Fact[] = [{ label: 'State', value: <StateBadge state={certification.state} /> }]
  if (certification.certified_at) {
    facts.push(
      {
        label: 'Reference owner',
        value: certification.reference_owner?.email ?? certification.reference_owner?.user_id ?? '',
      },
      {
        label: 'Certified by',
        value: certification.admin_override
          ? `${certification.certified_by_email ?? certification.certified_by} (admin, on the owner’s behalf)`
          : (certification.certified_by_email ?? certification.certified_by ?? ''),
      },
      { label: 'Certified at', value: <Timestamp value={certification.certified_at} /> },
    )
  }
  const { check } = row
  if (check) {
    facts.push({ label: 'Last check', value: checkOutcome(check) })
    facts.push({
      label: 'Next scheduled sweep',
      value: check.next_sweep_at ? (
        <Timestamp value={check.next_sweep_at} />
      ) : (
        'Not checked automatically: no artifact uses this query.'
      ),
    })
  }
  return (
    <div className="tw:flex tw:flex-col tw:gap-3">
      <FactList facts={facts} />
      {certification.state === 'stale' && (
        <Note tone="warn">{staleReason(certification.reason)} Certify it again to restore it.</Note>
      )}
      {certification.state === 'uncertified' && (
        <Note tone="neutral">
          This query is not certified.
          {row.owner
            ? ' Its owner or an admin can certify it.'
            : ' An admin assigns an owner who can certify it.'}
        </Note>
      )}
      {reference && (
        <>
          <Subheading className="tw:text-sm">Reference run</Subheading>
          <FactList
            facts={[
              { label: 'Parameters', value: <code>{JSON.stringify(reference.params)}</code> },
              {
                label: 'Tolerance',
                value: toleranceText(reference.tolerance),
              },
            ]}
          />
          <CodeBlock
            code={JSON.stringify(reference.expected_result, null, 2)}
            label="Expected result"
          />
        </>
      )}
    </div>
  )
}

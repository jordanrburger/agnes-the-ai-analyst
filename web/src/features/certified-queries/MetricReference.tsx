import { AppLink, FactList, Note, Timestamp } from '../../patterns'
import { certifiedQueryPath } from './url'
import { StatusMark } from '../../patterns/StatusMark'

export interface MetricReferenceBlock {
  state?: string
  reason?: string | null
  certified_query_id?: string
  certified_query_slug?: string | null
  last_compared_at?: string | null
  reference_request?: { from?: string; to?: string } | null
}

const LAPSE_TEXT: Record<string, string> = {
  query_deleted: 'The certified query was deleted.',
  certification_revoked: 'The certification was revoked.',
  certification_stale: 'The certified query changed since it was certified.',
  daily_check_failed: 'The scheduled check of the certified query failed.',
  certification_replaced:
    'The certified query was certified again. Approve the metric again to compare it with the new certification.',
}

export function lapseText(reason: string | null | undefined): string {
  return (reason && LAPSE_TEXT[reason]) || 'The reference is no longer current.'
}

export function MetricReference({ reference }: { reference: MetricReferenceBlock }) {
  const lapsed = reference.state === 'lapsed'
  const slug = reference.certified_query_slug
  const ref = slug ?? reference.certified_query_id ?? ''
  const period = reference.reference_request
  return (
    <div className="tw:flex tw:flex-col tw:gap-3">
      <FactList
        facts={[
          {
            label: 'Certified query',
            value: slug ? <AppLink href={certifiedQueryPath(slug)}>{slug}</AppLink> : ref,
          },
          {
            label: 'Reference',
            value: (
              <span data-state={reference.state}>
                <StatusMark
                  tone={lapsed ? 'needs-you' : 'ready'}
                  label={lapsed ? 'Lapsed' : 'OK'}
                />
              </span>
            ),
          },
          {
            label: 'Period',
            value: period?.from && period?.to ? `${period.from} to ${period.to}` : '',
          },
          {
            label: 'Last compared',
            value: reference.last_compared_at ? (
              <Timestamp value={reference.last_compared_at} />
            ) : (
              ''
            ),
          },
        ].filter((fact) => fact.value !== '')}
      />
      {lapsed && (
        <div role="alert">
          <Note tone="warn">{lapseText(reference.reason)}</Note>
        </div>
      )}
    </div>
  )
}

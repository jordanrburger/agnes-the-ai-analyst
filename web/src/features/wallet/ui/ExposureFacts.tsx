import { AsOf } from './AsOf'
import { money } from './money'
import type { ExposureView } from './types'

export interface ExposureFactsProps {
  title: string
  exposure: ExposureView | null | undefined
  error?: string | null
}

export function ExposureFacts({ title, exposure, error }: ExposureFactsProps) {
  return (
    <section aria-label={title} className="tw:flex tw:flex-col tw:gap-1">
      <strong>{title}</strong>
      {exposure ? (
        <>
          <dl className="tw:grid tw:grid-cols-[auto_1fr] tw:gap-x-4 tw:gap-y-1 tw:m-0">
            <dt>Signed, can still settle</dt>
            <dd className="tw:m-0">{money(exposure.signed_usd)}</dd>
            <dt>Reserved, not signed</dt>
            <dd className="tw:m-0">{money(exposure.reserved_usd)}</dd>
            <dt>Pending Purchases</dt>
            <dd className="tw:m-0">{exposure.count}</dd>
          </dl>
          <AsOf at={exposure.as_of} />
        </>
      ) : (
        <span>{error ? `Unknown (${error})` : 'Unknown'}</span>
      )}
    </section>
  )
}

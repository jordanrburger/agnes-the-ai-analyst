import { Button } from '@keboola/design'
import { CalendarClock, OctagonAlert } from '@keboola/design/icons'
import { AppLink } from '../../patterns'
import { StateView } from '../../patterns/StateView'
import { TRUST_LINK_LABEL, type TrustLink, type TrustView } from './trustModel'

type Hrefs = Partial<Record<TrustLink, string>>

function LinkButton({
  link,
  hrefs,
  variant,
}: {
  link: TrustLink | null
  hrefs: Hrefs
  variant: 'primary' | 'secondary'
}) {
  const href = link ? hrefs[link] : undefined
  if (!link || !href) return null
  return (
    <Button asChild size={variant === 'secondary' ? 'small' : undefined} variant={variant}>
      <AppLink href={href}>{TRUST_LINK_LABEL[link]}</AppLink>
    </Button>
  )
}

/**
 * The bar above an app page whose month data is old, or shown although it isn't ready. It can't be
 * closed: it goes once the app's check says the data is fine.
 */
export function TrustBar({ view, hrefs }: { view: TrustView; hrefs: Hrefs }) {
  if (view.kind !== 'stale' && view.kind !== 'not_ready') return null
  const stale = view.kind === 'stale'
  return (
    <section
      className="flag-bar trust-bar"
      data-tone={stale ? 'decide' : 'blocks'}
      aria-label={stale ? 'Old data' : 'Numbers not ready'}
      role="status"
      tabIndex={-1}
    >
      <p className="flag-bar__why trust-bar__text">
        <span className="flag-tag" data-tone={stale ? 'warn' : 'danger'}>
          {stale ? 'Old data' : 'Not ready'}
        </span>
        <span>{view.text}</span>
      </p>
      <span className="flag-bar__actions">
        <LinkButton link={view.link} hrefs={hrefs} variant="secondary" />
      </span>
    </section>
  )
}

/** The stop that covers an app page whose month isn't ready, like the page's own "isn't answering" state. */
export function TrustStop({
  view,
  hrefs,
  onShowAnyway,
}: {
  view: TrustView
  hrefs: Hrefs
  onShowAnyway: () => void
}) {
  if (view.kind !== 'stop') return null
  const failed = view.link === 'details' || view.reasons.length > 0
  return (
    <StateView
      size="page"
      state="failed"
      icon={failed ? <OctagonAlert aria-hidden /> : <CalendarClock aria-hidden />}
      title={view.title}
      message={
        <span className="trust-stop">
          <span className="trust-stop__message">{view.message}</span>
          {view.reasons.length > 0 ? (
            <ul className="trust-stop__reasons">
              {view.reasons.map((reason) => (
                <li key={reason}>{reason}</li>
              ))}
              {view.more > 0 ? <li>{`and ${view.more} more`}</li> : null}
            </ul>
          ) : null}
        </span>
      }
      action={
        <div className="tw:flex tw:flex-wrap tw:justify-center tw:gap-2">
          <LinkButton link={view.link} hrefs={hrefs} variant="primary" />
          <Button variant="secondary" onClick={onShowAnyway}>
            Show the numbers anyway
          </Button>
        </div>
      }
    />
  )
}

import { Button } from '@keboola/design'
import { useEffect, useState } from 'react'
import { IconButton } from '../../patterns/IconButton'
import { AppLink } from '../../patterns'
import { StateView } from '../../patterns/StateView'
import type { FrameTarget } from './model'
import type { GrantState } from './usePreviewGrant'
import { useBrand } from '../../brand'

const SLEEP_NOTE = 'Opening the app…'

function OpenElsewhere({ href }: { href: string }) {
  return (
    <IconButton asChild variant="secondary" label="Open the app in a new tab">
      <AppLink href={href} external>
        Open in a new tab
      </AppLink>
    </IconButton>
  )
}

function Frame({
  src,
  title,
  onLoadStart,
}: {
  src: string
  title: string
  onLoadStart?: (startedAt: number | null) => void
}) {
  const [loaded, setLoaded] = useState(false)
  useEffect(() => {
    onLoadStart?.(loaded ? null : Date.now())
  }, [loaded, onLoadStart])
  useEffect(() => () => onLoadStart?.(null), [onLoadStart])
  return (
    <div className="app-frame tw:relative tw:h-0 tw:min-h-0 tw:w-full tw:flex-1">
      <iframe
        src={src}
        title={title}
        referrerPolicy="no-referrer"
        onLoad={() => setLoaded(true)}
        className="tw:absolute tw:inset-0 tw:h-full tw:w-full tw:border-0"
      />
      {!loaded && (
        <div className="tw:absolute tw:inset-0 tw:bg-background">
          <StateView state="loading" message={SLEEP_NOTE} />
        </div>
      )}
    </div>
  )
}

export interface AppCanvasProps {
  grant: GrantState
  target: FrameTarget
  title: string
  openHref: string
  onRetry: () => void
  onLoadStart?: (startedAt: number | null) => void
}

const ownerOnlyMessage = (brand: string) =>
  `Showing it here needs an app address of its own, which this app doesn't have yet. Only its owner can view it inside ${brand} on the shared address. You can still open it in a new tab.`

export function AppCanvas({
  grant,
  target,
  title,
  openHref,
  onRetry,
  onLoadStart,
}: AppCanvasProps) {
  const brand = useBrand()
  if (target.mode === 'owner_only')
    return (
      <StateView
        size="page"
        state="blocked"
        title={`This app can't be shown inside ${brand.full} here`}
        message={ownerOnlyMessage(brand.full)}
        action={<OpenElsewhere href={openHref} />}
      />
    )
  if (target.mode === 'preview' && grant === 'granting')
    return <StateView state="loading" message={SLEEP_NOTE} />
  if (target.mode === 'preview' && grant === 'denied')
    return (
      <StateView
        size="page"
        state="blocked"
        title="You can't open this app"
        message="Ask the app's owner to share it with you."
      />
    )
  if (target.mode === 'preview' && grant === 'unavailable')
    return (
      <StateView
        size="page"
        state="blocked"
        title={`This app can't be shown inside ${brand.full}`}
        message="Showing it here needs the preview path or an app address of its own, which this instance doesn't offer for this app. You can still open it in a new tab."
        action={<OpenElsewhere href={openHref} />}
      />
    )
  if (target.mode === 'preview' && grant === 'failed')
    return (
      <StateView
        size="page"
        state="failed"
        title="Couldn't open the app"
        message={`${brand.full} couldn't get the app ready to show. Try again, or open it in a new tab.`}
        action={
          <Button variant="secondary" onClick={onRetry}>
            Try again
          </Button>
        }
      />
    )
  return <Frame key={target.src} src={target.src} title={title} onLoadStart={onLoadStart} />
}

export function SettingsBlocked({
  title,
  message,
  href,
}: {
  title: string
  message: string
  href: string
}) {
  return (
    <StateView
      size="page"
      state="blocked"
      title={title}
      message={message}
      action={
        <Button asChild variant="secondary">
          <AppLink href={href}>App settings</AppLink>
        </Button>
      }
    />
  )
}

export function LoadFailed({ onRetry }: { onRetry: () => void }) {
  const brand = useBrand()
  return (
    <StateView
      size="page"
      state="failed"
      title="Couldn't load the app"
      message={`${brand.full} couldn't load this app's details.`}
      action={
        <Button variant="secondary" onClick={onRetry}>
          Try again
        </Button>
      }
    />
  )
}

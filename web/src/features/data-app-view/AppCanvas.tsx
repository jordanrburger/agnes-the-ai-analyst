import { Button, Link } from '@keboola/design'
import { useState } from 'react'
import { IconButton } from '../../patterns/IconButton'
import { AppLink } from '../../patterns'
import { StateView } from '../../patterns/StateView'
import type { GrantState } from './usePreviewGrant'

const SLEEP_NOTE = 'Opening the app. An app that was asleep starts first, which can take a moment.'

function OpenElsewhere({ href }: { href: string }) {
  return (
    <IconButton asChild variant="secondary" label="Open the app in a new tab">
      <Link href={href}>Open in a new tab ↗</Link>
    </IconButton>
  )
}

function Frame({ src, title }: { src: string; title: string }) {
  const [loaded, setLoaded] = useState(false)
  return (
    <div
      className="tw:relative tw:w-full"
      style={{ height: 'calc(100dvh - 14rem)', minHeight: 384 }}
    >
      <iframe
        src={src}
        title={title}
        onLoad={() => setLoaded(true)}
        className="tw:h-full tw:w-full tw:border-0"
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
  src: string
  title: string
  openHref: string
  onRetry: () => void
}

export function AppCanvas({ grant, src, title, openHref, onRetry }: AppCanvasProps) {
  if (grant === 'granting') return <StateView state="loading" message={SLEEP_NOTE} />
  if (grant === 'denied')
    return (
      <StateView
        size="page"
        state="blocked"
        title="You can't open this app"
        message="Ask the app's owner to share it with you."
      />
    )
  if (grant === 'unavailable')
    return (
      <StateView
        size="page"
        state="blocked"
        title="This app can't be shown inside Agnes"
        message="Showing it here needs the preview path or an app address of its own, which this instance doesn't offer for this app. You can still open it in a new tab."
        action={<OpenElsewhere href={openHref} />}
      />
    )
  if (grant === 'failed')
    return (
      <StateView
        size="page"
        state="failed"
        title="Couldn't open the app"
        message="Agnes couldn't get the app ready to show. Try again, or open it in a new tab."
        action={
          <Button variant="secondary" onClick={onRetry}>
            Try again
          </Button>
        }
      />
    )
  return <Frame key={src} src={src} title={title} />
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
  return (
    <StateView
      size="page"
      state="failed"
      title="Couldn't load the app"
      message="Agnes couldn't load this app's details."
      action={
        <Button variant="secondary" onClick={onRetry}>
          Try again
        </Button>
      }
    />
  )
}

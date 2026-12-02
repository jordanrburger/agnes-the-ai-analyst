import { Button } from '@keboola/design'
import { ExternalLink, FilePen, Pause, Trash2, Upload, WifiOff } from 'lucide-react'
import { AppLink } from '../../patterns'
import { StateView } from '../../patterns/StateView'
import { externalHost, type UnavailableView } from './unavailable'

export interface UnavailableStateProps {
  view: UnavailableView
  appName: string
  url: string | null | undefined
  ownerName: string
  ownerEmail: string | null | undefined
  settingsHref: string
  logsHref: string
  pageHref: string
  starting: boolean
  onStart: () => void
  retrying?: boolean
  onRetry?: () => void
}

export function UnavailableState({
  view,
  appName,
  url,
  ownerName,
  ownerEmail,
  settingsHref,
  logsHref,
  pageHref,
  starting,
  onStart,
  retrying = false,
  onRetry,
}: UnavailableStateProps) {
  const host = externalHost(url)
  const askOwner = ownerEmail ? (
    <Button asChild variant="secondary">
      <AppLink
        href={`mailto:${ownerEmail}?subject=${encodeURIComponent(appName)}`}
        external
        externalMark={false}
      >
        {`Email ${ownerName}`}
      </AppLink>
    </Button>
  ) : null
  const logs = (
    <Button asChild variant="secondary">
      <AppLink href={`${settingsHref}#logs`}>Open logs</AppLink>
    </Button>
  )
  const action =
    view.action === 'retry' ? (
      <div className="tw:flex tw:flex-wrap tw:justify-center tw:gap-2">
        <Button disabled={retrying} onClick={onRetry}>
          {retrying ? 'Checking…' : 'Try again'}
        </Button>
        {view.also === 'logs' ? logs : view.also === 'ask_owner' ? askOwner : null}
      </div>
    ) : view.action === 'start' ? (
      <Button disabled={starting} onClick={onStart}>
        {starting ? 'Starting…' : 'Start'}
      </Button>
    ) : view.action === 'external' && url ? (
      <Button asChild>
        <AppLink href={url} external>
          {host ? `Open on ${host}` : 'Open'}
        </AppLink>
      </Button>
    ) : view.action === 'ask_owner' && ownerEmail ? (
      <Button asChild variant="secondary">
        <AppLink
          href={`mailto:${ownerEmail}?subject=${encodeURIComponent(appName)}`}
          external
          externalMark={false}
        >
          {`Email ${ownerName}`}
        </AppLink>
      </Button>
    ) : view.action === 'settings' || view.action === 'logs' || view.action === 'draft' ? (
      <Button asChild variant="secondary">
        <AppLink
          href={
            view.action === 'logs' ? logsHref : view.action === 'draft' ? pageHref : settingsHref
          }
        >
          {view.action === 'logs'
            ? 'Open logs'
            : view.action === 'draft'
              ? 'Open draft'
              : 'Settings'}
        </AppLink>
      </Button>
    ) : undefined
  const icons = {
    stopped: <Pause aria-hidden />,
    external: <ExternalLink aria-hidden />,
    unpublished: <Upload aria-hidden />,
    trash: <Trash2 aria-hidden />,
    draft: <FilePen aria-hidden />,
    silent: <WifiOff aria-hidden />,
  }
  return (
    <StateView
      icon={view.icon ? icons[view.icon] : undefined}
      size="page"
      state={view.tone}
      title={view.title}
      message={view.message}
      action={action}
    />
  )
}

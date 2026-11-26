import { Button } from '@keboola/design'
import { ExternalLink, FilePen, Pause, Trash2, Upload } from 'lucide-react'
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
  starting: boolean
  onStart: () => void
}

export function UnavailableState({
  view,
  appName,
  url,
  ownerName,
  ownerEmail,
  settingsHref,
  starting,
  onStart,
}: UnavailableStateProps) {
  const host = externalHost(url)
  const action =
    view.action === 'start' ? (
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
        <AppLink href={view.action === 'logs' ? `${settingsHref}#logs` : settingsHref}>
          {view.action === 'logs'
            ? 'Open logs'
            : view.action === 'draft'
              ? 'Open draft'
              : 'App settings'}
        </AppLink>
      </Button>
    ) : undefined
  const icons = {
    stopped: <Pause aria-hidden />,
    external: <ExternalLink aria-hidden />,
    unpublished: <Upload aria-hidden />,
    trash: <Trash2 aria-hidden />,
    draft: <FilePen aria-hidden />,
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

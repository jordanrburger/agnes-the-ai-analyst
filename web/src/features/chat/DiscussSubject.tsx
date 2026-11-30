import { Button } from '@keboola/design'
import { AppLink } from '../../patterns/AppLink'
import { TEXT_LINK } from '../../patterns/textLink'

export interface DiscussSubjectProps {
  title: string
  href: string
  version: number | null
  foldLabel: string | null
  onDock: (() => void) | null
  onNewConversation: (() => void) | null
  newBusy: boolean
}

export const DiscussSubject = ({
  title,
  href,
  version,
  foldLabel,
  onDock,
  onNewConversation,
  newBusy,
}: DiscussSubjectProps) => (
  <p className="tw:m-0 tw:flex tw:flex-wrap tw:items-center tw:gap-x-2 tw:gap-y-1 tw:text-sm">
    <span className="tw:text-muted-foreground">Discussing:</span>
    {href ? (
      <AppLink href={href} external className={TEXT_LINK}>
        {title}
      </AppLink>
    ) : (
      <span className="tw:font-medium">{title}</span>
    )}
    {version !== null && <span className="tw:text-muted-foreground">{`· v${version}`}</span>}
    {foldLabel && (
      <span className="tw:text-muted-foreground">{`· incorporating comment “${foldLabel}”`}</span>
    )}
    {onDock && (
      <Button variant="invisible" size="small" onClick={onDock}>
        Show beside chat
      </Button>
    )}
    {onNewConversation && (
      <Button variant="invisible" size="small" onClick={onNewConversation} disabled={newBusy}>
        New conversation
      </Button>
    )}
  </p>
)

import { Badge, Button, Tooltip } from '@keboola/design'
import { useState } from 'react'
import { AppLink } from '../../patterns/AppLink'
import { httpHref } from './artifactTarget'
import {
  moreLabel,
  roleBadges,
  rowTitle,
  rowVersion,
  STRIP_LABEL_HINT,
  STRIP_VISIBLE,
} from './artifactStrip'
import type { ConversationArtifact } from './model'
import { TEXT_LINK } from '../../patterns/textLink'

export interface StripDock {
  can: (item: ConversationArtifact) => boolean
  show: (item: ConversationArtifact) => void
}

const Row = ({ item, dock }: { item: ConversationArtifact; dock: StripDock | null }) => {
  const href = httpHref(item.url)
  const version = rowVersion(item)
  return (
    <span className="tw:inline-flex tw:flex-wrap tw:items-center tw:gap-1.5">
      {href ? (
        <AppLink href={href} external className={TEXT_LINK}>
          {rowTitle(item)}
        </AppLink>
      ) : (
        <span className="tw:font-medium">{rowTitle(item)}</span>
      )}
      {version && <span className="tw:text-muted-foreground">{version}</span>}
      {roleBadges(item).map((badge) => (
        <Badge key={badge.key} color="gray-inverse">
          {badge.href ? (
            <AppLink href={badge.href} external>
              {badge.text}
            </AppLink>
          ) : (
            badge.text
          )}
        </Badge>
      ))}
      {dock?.can(item) && (
        <Button variant="invisible" size="small" onClick={() => dock.show(item)}>
          Show beside chat
        </Button>
      )}
    </span>
  )
}

export const ArtifactsStrip = ({
  items,
  dock,
}: {
  items: readonly ConversationArtifact[]
  dock: StripDock | null
}) => {
  const [expanded, setExpanded] = useState(false)
  if (items.length === 0) return null
  const folds = items.length > STRIP_VISIBLE
  const shown = folds && !expanded ? items.slice(0, STRIP_VISIBLE) : items
  return (
    <div className="tw:flex tw:flex-wrap tw:items-center tw:gap-x-3 tw:gap-y-1 tw:text-sm">
      <Tooltip tooltip={STRIP_LABEL_HINT}>
        <span className="tw:text-muted-foreground">Artifacts in this conversation:</span>
      </Tooltip>
      {shown.map((item) => (
        <Row key={`${item.artifact_id}-${item.share_id ?? ''}`} item={item} dock={dock} />
      ))}
      {folds && (
        <Button
          variant="invisible"
          size="small"
          aria-expanded={expanded}
          onClick={() => setExpanded((open) => !open)}
        >
          {moreLabel(items.length, expanded)}
        </Button>
      )}
    </div>
  )
}

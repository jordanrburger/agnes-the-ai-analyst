import { Badge } from '@keboola/design'
import { XIcon } from '@keboola/design/icons'
import type { ReactNode } from 'react'
import { IconButton, OverflowMenu, StatusMark, type OverflowMenuItem } from '../../patterns'
import type { FlowLane } from '../../patterns/flowLayout'
import type { StatusTone } from '../../patterns/statusWords'
import { PartyMark } from './PartyMark'

export function StepCardHead({
  kindLabel,
  status,
  title,
  lane,
  menu,
  onClose,
}: {
  kindLabel?: ReactNode
  status?: { tone: StatusTone; label: string }
  title: string
  lane?: FlowLane
  menu?: readonly OverflowMenuItem[]
  onClose?: () => void
}) {
  return (
    <div className="tw:flex tw:flex-col tw:gap-1.5">
      <div className="step-card-head tw:flex tw:items-center tw:gap-1">
        <div className="tw:flex tw:min-w-0 tw:flex-1 tw:flex-wrap tw:items-center tw:gap-2 tw:text-xs">
          {kindLabel && (
            <Badge variant="pill" color="gray-inverse">
              {kindLabel}
            </Badge>
          )}
          {status && (
            <span className="tw:contents" title={status.label}>
              <StatusMark {...status} glyph={status.tone === 'waiting'} />
            </span>
          )}
        </div>
        {menu && menu.length > 0 && (
          <OverflowMenu label={`More for ${title}`} items={[...menu]} variant="invisible" />
        )}
        {onClose && (
          <IconButton variant="invisible" size="icon-sm" label="Close" onClick={onClose}>
            <XIcon size={16} aria-hidden />
          </IconButton>
        )}
      </div>
      <span className="tw:text-sm tw:font-semibold tw:wrap-anywhere">{title}</span>
      {lane && (
        <span className="tw:flex tw:min-w-0 tw:items-center tw:gap-2 tw:text-xs">
          <PartyMark lane={lane} />
          <span className="tw:truncate tw:font-semibold" title={lane.label}>
            {lane.label}
          </span>
          {lane.subtitle && (
            <span className="tw:truncate tw:text-muted-foreground" title={lane.subtitle}>
              {lane.subtitle}
            </span>
          )}
        </span>
      )}
    </div>
  )
}

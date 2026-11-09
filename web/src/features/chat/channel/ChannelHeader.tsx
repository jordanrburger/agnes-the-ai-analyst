import { Button } from '@keboola/design'
import type { ReactNode } from 'react'
import { AppLink } from '../../../patterns'
import { settingsPath, type Channel, type ChannelMember } from '../../channels/api'
import { agentNameOf, isManager } from './channelCopy'
import { MembersPopover } from './MembersPopover'

export const ChannelHeader = ({
  channel,
  members,
  panelAllowed,
  showSettings,
  onMembersOpen,
  kindLabel = 'Channel with ',
  actions,
}: {
  channel: Channel
  members: readonly ChannelMember[]
  panelAllowed: boolean
  showSettings: boolean
  onMembersOpen: () => void
  kindLabel?: string
  actions?: ReactNode
}) => {
  const viewerId = channel.viewer_user_id ?? null
  const alone = members.length <= 1
  return (
    <header className="tw:flex tw:items-start tw:justify-between tw:gap-4">
      <div className="tw:flex tw:min-w-0 tw:flex-col tw:gap-1">
        <p className="tw:m-0 tw:text-xs tw:text-muted-foreground">
          {kindLabel}
          {panelAllowed ? (
            <AppLink
              href={`/agents?open=${encodeURIComponent(channel.agent_id)}`}
              className="tw:text-primary"
            >
              {agentNameOf(channel)}
            </AppLink>
          ) : (
            <span title="Agent in this channel">{agentNameOf(channel)}</span>
          )}
        </p>
        <h2 className="tw:m-0 tw:truncate tw:text-xl tw:font-semibold" title={channel.name}>
          {channel.name}
        </h2>
        <MembersPopover
          members={members}
          viewerId={viewerId}
          addHref={alone && isManager(channel) ? settingsPath(channel.id) : null}
          onOpen={onMembersOpen}
        />
      </div>
      <div className="tw:flex tw:flex-wrap tw:items-center tw:gap-2">
        {actions}
        {showSettings && (
          <Button variant="secondary" size="small" asChild>
            <AppLink href={settingsPath(channel.id)}>Settings</AppLink>
          </Button>
        )}
      </div>
    </header>
  )
}

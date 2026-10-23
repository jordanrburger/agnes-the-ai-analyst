import { Button } from '@keboola/design'
import { Fragment, type CSSProperties, type RefObject } from 'react'
import type { ChannelMessage as Message } from './channelApi'
import { ChannelMessage } from './ChannelMessage'
import type { NewDivider } from './divider'
import type { MentionKind } from './mentions'

const DIVIDER_RULE: CSSProperties = {
  backgroundColor: 'color-mix(in srgb, var(--ds-primary) 30%, transparent)',
}
const DIVIDER_HIGHLIGHT: CSSProperties = {
  backgroundColor: 'color-mix(in srgb, var(--ds-primary) 5%, transparent)',
}

export const MessageList = ({
  scrollRef,
  onScroll,
  messages,
  earlierLabel,
  loadingEarlier,
  onLoadEarlier,
  divider,
  highlight,
  agentName,
  agentId,
  viewerId,
  viewerEmail,
  targets,
  register,
}: {
  scrollRef: RefObject<HTMLDivElement | null>
  onScroll: () => void
  messages: readonly Message[]
  earlierLabel: string | null
  loadingEarlier: boolean
  onLoadEarlier: () => void
  divider: NewDivider | null
  highlight: boolean
  agentName: string
  agentId: string
  viewerId: string | null
  viewerEmail: string | undefined
  targets: ReadonlyMap<string, MentionKind>
  register: (seq: number) => (node: HTMLElement | null) => void | (() => void)
}) => {
  const separator = divider && (
    <li
      key="new-divider"
      role="separator"
      className="tw:flex tw:items-center tw:gap-2 tw:text-xs tw:font-medium tw:text-primary"
    >
      <span className="tw:h-px tw:flex-1" style={DIVIDER_RULE} />
      {divider.label}
      <span className="tw:h-px tw:flex-1" style={DIVIDER_RULE} />
    </li>
  )
  return (
    <div
      ref={scrollRef}
      onScroll={onScroll}
      className="tw:flex tw:min-h-0 tw:flex-1 tw:flex-col tw:gap-3 tw:overflow-y-auto"
    >
      {earlierLabel && (
        <Button
          variant="secondary"
          size="small"
          className="tw:self-center"
          disabled={loadingEarlier}
          onClick={onLoadEarlier}
        >
          {earlierLabel}
        </Button>
      )}
      <ol
        role="log"
        aria-live="polite"
        aria-label="Messages"
        className="tw:m-0 tw:flex tw:list-none tw:flex-col tw:gap-3 tw:p-0"
      >
        {divider && divider.beforeSeq === null && separator}
        {messages.map((message) => (
          <Fragment key={message.seq}>
            {divider && divider.beforeSeq === message.seq && separator}
            <li
              ref={register(message.seq)}
              className="tw:rounded-lg tw:transition-colors"
              style={highlight && divider?.seqs.has(message.seq) ? DIVIDER_HIGHLIGHT : undefined}
            >
              <ChannelMessage
                message={message}
                agentName={agentName}
                agentId={agentId}
                viewerId={viewerId}
                viewerEmail={viewerEmail}
                targets={targets}
              />
            </li>
          </Fragment>
        ))}
      </ol>
    </div>
  )
}

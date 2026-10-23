import { PromptInput, type PromptCommand } from '@keboola/design'
import { useMemo, useRef, useState } from 'react'
import type { Channel, ChannelMember } from '../../channels/api'
import { NO_MENTION_MATCH, agentNameOf } from './channelCopy'
import { helpLineOf, placeholderOf, type AskState } from './composerState'
import { MentionRow } from './MentionRow'
import { insertMention, memberOptions, type MentionOption } from './mentions'

const optionsOf = (
  channel: Channel,
  members: readonly ChannelMember[],
  ask: AskState,
): MentionOption[] => {
  const archived = channel.status === 'archived'
  const agent: MentionOption[] = channel.agent_slug
    ? [
        {
          kind: 'agent',
          handle: channel.agent_slug,
          label: agentNameOf(channel),
          detail: 'agent',
          disabled: archived || !ask.allowed,
          reason: archived ? 'This channel is archived.' : ask.reason,
        },
      ]
    : []
  return [...agent, ...memberOptions(members, channel.viewer_user_id ?? null, channel.agent_slug)]
}

export const ChannelComposer = ({
  channel,
  members,
  ask,
  closed,
  sending,
  onSend,
  onRefused,
}: {
  channel: Channel
  members: readonly ChannelMember[]
  ask: AskState
  closed: boolean
  sending: boolean
  onSend: (text: string) => Promise<boolean>
  onRefused: (reason: string) => void
}) => {
  const [value, setValue] = useState('')
  const valueRef = useRef('')
  const previousRef = useRef('')
  const textareaRef = useRef<HTMLTextAreaElement | null>(null)
  const archived = channel.status === 'archived'
  const options = useMemo(() => optionsOf(channel, members, ask), [channel, members, ask])
  const mentions = useMemo<PromptCommand[]>(
    () =>
      options.map((option) => ({
        label: `${option.label} @${option.handle} ${option.detail}`,
        value: `@${option.handle}`,
        group: option.kind === 'agent' ? 'Agent' : 'People',
        content: <MentionRow option={option} agentId={channel.agent_id} />,
        onSelect: option.disabled ? () => onRefused(option.reason) : undefined,
      })),
    [options, channel.agent_id, onRefused],
  )
  const change = (next: string) => {
    previousRef.current = valueRef.current
    valueRef.current = next
    setValue(next)
  }
  const mentioned = (item: PromptCommand) => {
    const inserted = insertMention(previousRef.current, valueRef.current, item.value.slice(1))
    valueRef.current = inserted.value
    setValue(inserted.value)
    requestAnimationFrame(() =>
      textareaRef.current?.setSelectionRange(inserted.caret, inserted.caret),
    )
  }
  return (
    <div className="tw:flex tw:flex-col tw:gap-1">
      <PromptInput
        value={value}
        onValueChange={change}
        onSend={(text) => {
          const trimmed = text.trim()
          if (!trimmed) return
          void onSend(trimmed).then((sent) => {
            if (sent) change('')
          })
        }}
        textareaRef={textareaRef}
        status="ready"
        disabled={archived || closed}
        disableSubmit={sending}
        mentions={mentions}
        onMentionSelect={mentioned}
        mentionsEmptyText={NO_MENTION_MATCH}
        placeholder={placeholderOf(archived, closed)}
        aria-label="Message"
      />
      <p className="tw:m-0 tw:px-1 tw:text-xs tw:text-muted-foreground">
        {helpLineOf(channel, ask)}
      </p>
    </div>
  )
}

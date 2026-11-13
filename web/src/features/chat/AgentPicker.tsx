import { Button, ChatNotice, Command, Popover } from '@keboola/design'
import { Check, ChevronDown } from '@keboola/design/icons'
import { useState } from 'react'
import { AgentAvatar } from '../../patterns/AgentAvatar'
import { AppLink } from '../../patterns/AppLink'
import {
  AGENT_REFUSAL_COPY,
  NO_AGENT_MATCH,
  agentGroups,
  hasChoice,
  groupSize,
  type AgentChoice,
  type SessionRecency,
} from './agentChoices'
import type { PickerAgent } from './api'
import { RecordTitle } from '../../patterns/RecordTitle'

const Row = ({
  choice,
  current,
  onPick,
}: {
  choice: AgentChoice
  current: boolean
  onPick: (choice: AgentChoice) => void
}) => (
  <Command.Item
    value={choice.id ?? 'default'}
    onSelect={() => onPick(choice)}
    icon={
      <AgentAvatar
        seed={choice.id ?? 'default'}
        size={24}
        kind={choice.group === 'default' ? 'default' : 'named'}
      />
    }
  >
    <span className="tw:flex tw:min-w-0 tw:flex-1 tw:flex-col">
      <span className="tw:truncate" title={choice.label}>
        {choice.label}
      </span>
      {choice.hint && (
        <span className="tw:truncate tw:text-xs tw:text-muted-foreground" title={choice.hint}>
          {choice.hint}
        </span>
      )}
    </span>
    {current && <Check aria-hidden size={16} />}
  </Command.Item>
)

export const AgentPicker = ({
  agents,
  sessions,
  brand,
  selectedId,
  refused,
  onPick,
}: {
  agents: readonly PickerAgent[]
  sessions: readonly SessionRecency[]
  brand: string
  selectedId: string | null
  refused: boolean
  onPick: (choice: AgentChoice) => void
}) => {
  const [open, setOpen] = useState(false)
  const [query, setQuery] = useState('')
  const everything = agentGroups(agents, sessions, brand, '')
  const groups = agentGroups(agents, sessions, brand, query)
  const selected = agents.find((a) => a.id === selectedId)
  const label = selected?.name || brand
  const identity = <span>{label}</span>
  return (
    <div className="tw:flex tw:flex-col tw:items-center tw:gap-2">
      {hasChoice(everything) ? (
        <RecordTitle className="chat-landing__agent tw:m-0">
          <Popover
            open={open}
            onOpenChange={(next) => {
              setOpen(next)
              if (!next) setQuery('')
            }}
          >
            <Popover.Trigger asChild>
              <Button
                variant="invisible"
                aria-haspopup="listbox"
                title="Choose which agent to chat with"
                className="tw:text-2xl tw:font-semibold"
              >
                {identity}
                <ChevronDown aria-hidden size={20} />
              </Button>
            </Popover.Trigger>
            <Popover.Content align="start" collisionPadding={16} className="tw:w-80 tw:p-0">
              <Command loop shouldFilter={false}>
                <Command.Content>
                  <Command.Input
                    aria-label="Filter agents"
                    placeholder="Filter agents"
                    autoFocus
                    value={query}
                    onValueChange={setQuery}
                  />
                  <Command.List aria-label="Choose an agent" className="tw:max-h-64">
                    {groupSize(groups) === 0 && (
                      <p className="tw:m-0 tw:px-3 tw:py-2 tw:text-sm tw:text-muted-foreground">
                        {NO_AGENT_MATCH}
                      </p>
                    )}
                    {groups.entry && (
                      <Row
                        choice={groups.entry}
                        current={selectedId === null}
                        onPick={(choice) => {
                          setOpen(false)
                          onPick(choice)
                        }}
                      />
                    )}
                    {groups.own.length > 0 && (
                      <Command.Group heading="Your agents">
                        {groups.own.map((choice) => (
                          <Row
                            key={choice.id}
                            choice={choice}
                            current={selectedId === choice.id}
                            onPick={(picked) => {
                              setOpen(false)
                              onPick(picked)
                            }}
                          />
                        ))}
                      </Command.Group>
                    )}
                    {groups.shared.length > 0 && (
                      <Command.Group heading="Shared with you">
                        {groups.shared.map((choice) => (
                          <Row
                            key={choice.id}
                            choice={choice}
                            current={selectedId === choice.id}
                            onPick={(picked) => {
                              setOpen(false)
                              onPick(picked)
                            }}
                          />
                        ))}
                      </Command.Group>
                    )}
                  </Command.List>
                  <AppLink
                    href="/agents"
                    className="tw:block tw:border-t tw:px-3 tw:py-2 tw:text-sm tw:text-primary"
                  >
                    Manage agents
                  </AppLink>
                </Command.Content>
              </Command>
            </Popover.Content>
          </Popover>
        </RecordTitle>
      ) : (
        <RecordTitle className="chat-landing__agent tw:m-0 tw:text-2xl tw:font-semibold">
          {identity}
        </RecordTitle>
      )}
      {refused && <ChatNotice tone="info">{AGENT_REFUSAL_COPY}</ChatNotice>}
    </div>
  )
}

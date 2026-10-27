import { Button } from '@keboola/design'
import { ChevronDown, ChevronRight } from '@keboola/design/icons'
import { Note } from '../../../patterns'
import type { ChannelThread, ChannelViewClient } from './channelApi'
import { NO_DONE_TOPICS } from './channelCopy'
import { NewTopicForm } from './NewTopicForm'
import { TopicRow } from './TopicRow'

export const TopicsAside = ({
  client,
  channelId,
  threads,
  doneThreads,
  doneOpen,
  loadError,
  doneError,
  selectedId,
  onSelect,
  onToggleDone,
}: {
  client: ChannelViewClient
  channelId: string
  threads: readonly ChannelThread[]
  doneThreads: readonly ChannelThread[] | undefined
  doneOpen: boolean
  loadError: string | null
  doneError: string | null
  selectedId: string | null
  onSelect: (id: string) => void
  onToggleDone: () => void
}) => (
  <aside
    aria-label="Team topics"
    className="tw:flex tw:w-64 tw:shrink-0 tw:flex-col tw:gap-2 tw:overflow-y-auto"
  >
    <h3 className="tw:m-0 tw:text-sm tw:font-semibold">Team topics</h3>
    <NewTopicForm client={client} channelId={channelId} onCreated={onSelect} />
    {loadError && <Note tone="danger">{loadError}</Note>}
    <ul className="tw:m-0 tw:flex tw:list-none tw:flex-col tw:gap-1 tw:p-0">
      {threads.map((thread) => (
        <TopicRow
          key={thread.id}
          thread={thread}
          selected={thread.id === selectedId}
          onSelect={onSelect}
        />
      ))}
    </ul>
    <Button
      variant="invisible"
      size="small"
      aria-expanded={doneOpen}
      aria-controls="channel-done-topics"
      onClick={onToggleDone}
    >
      {doneOpen ? <ChevronDown aria-hidden size={16} /> : <ChevronRight aria-hidden size={16} />}
      Done team topics
    </Button>
    <div id="channel-done-topics" hidden={!doneOpen}>
      {doneError && <Note tone="danger">{doneError}</Note>}
      {doneThreads && doneThreads.length === 0 && (
        <p className="tw:m-0 tw:px-1 tw:text-xs tw:text-muted-foreground">{NO_DONE_TOPICS}</p>
      )}
      <ul className="tw:m-0 tw:flex tw:list-none tw:flex-col tw:gap-1 tw:p-0">
        {(doneThreads ?? []).map((thread) => (
          <TopicRow
            key={thread.id}
            thread={thread}
            selected={thread.id === selectedId}
            onSelect={onSelect}
          />
        ))}
      </ul>
    </div>
  </aside>
)

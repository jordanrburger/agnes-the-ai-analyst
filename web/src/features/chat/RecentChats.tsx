import { compareAt } from '../../chrome/history/model'
import { AppLink } from '../../patterns/AppLink'
import { LandingSection } from '../../patterns/LandingPage'
import { ListRow } from '../../patterns/ListRow'
import { Timestamp } from '../../patterns/Timestamp'
import type { SessionRow } from './api'

export const RECENT_CHATS = 3

export const recentChats = (rows: readonly SessionRow[]): SessionRow[] =>
  rows
    .filter(
      (row) =>
        !row.archived &&
        !row.unattended &&
        !row.subject &&
        !row.artifact_chat &&
        row.agent_is_default !== false &&
        !row.agent_thread &&
        !!row.title?.trim() &&
        (row.message_count ?? 0) > 0,
    )
    .sort((a, b) => compareAt(b.last_message_at ?? '', a.last_message_at ?? ''))
    .slice(0, RECENT_CHATS)

export const RecentChats = ({ rows }: { rows: readonly SessionRow[] }) => {
  const shown = recentChats(rows)
  if (shown.length === 0) return null
  return (
    <LandingSection
      title="Pick up where you left off"
      aside={<AppLink href="/chats">All chats</AppLink>}
    >
      <div role="list" aria-label="Recent chats" className="tw:flex tw:flex-col">
        {shown.map((row) => (
          <div role="listitem" key={row.id}>
            <ListRow
              href={`/chat?session=${encodeURIComponent(row.id)}`}
              title={row.title}
              clamp={1}
              trailing={
                row.last_message_at ? (
                  <Timestamp value={row.last_message_at} mode="relative" focusable={false} />
                ) : undefined
              }
            />
          </div>
        ))}
      </div>
    </LandingSection>
  )
}

import { UserNoteLine } from './UserNoteLine'
import type { ChatApi } from './api'
import { pluralize } from '../../patterns/pluralize'

export const AutoNoted = ({
  notes,
  agentId,
  client,
}: {
  notes: readonly { id: string; content: string }[]
  agentId: string
  client: ChatApi
}) => (
  <section aria-label="Saved automatically" className="tw:flex tw:flex-col tw:gap-2">
    <p className="tw:m-0 tw:text-sm">
      {`${pluralize(notes.length, 'note')} saved automatically from your recent conversations:`}
    </p>
    {notes.map((n) => (
      <UserNoteLine
        key={n.id}
        client={client}
        note={{
          id: n.id,
          agentId,
          status: 'active',
          replaces: null,
          content: n.content,
          flagKinds: [],
          origin: 'observed',
          reason: '',
          scope: 'personal',
          canSuggest: false,
          reloaded: false,
        }}
      />
    ))}
  </section>
)

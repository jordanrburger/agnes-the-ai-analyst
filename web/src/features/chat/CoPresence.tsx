import { Badge } from '@keboola/design'
import { PersonAvatar } from '../../patterns/PersonAvatar'
import type { Participant } from './participants'

export const CoPresence = ({ participants }: { participants: readonly Participant[] }) => {
  if (participants.length === 0) return null
  return (
    <>
      <Badge color="gray-inverse">Co-drive</Badge>
      <span className="tw:inline-flex tw:gap-1">
        {participants.map((p) => (
          <span key={p.email} title={p.email} role="img" aria-label={p.email}>
            <PersonAvatar aria-hidden size={24} user={{ name: p.email, email: p.email }} />
          </span>
        ))}
      </span>
    </>
  )
}

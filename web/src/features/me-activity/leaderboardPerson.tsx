import { Badge } from '@keboola/design'
import { PersonAvatar } from '../../patterns/PersonAvatar'

export function LeaderboardPerson({
  name,
  team,
  isMe,
}: {
  name: string
  team: string
  isMe: boolean
}) {
  return (
    <div className="tw:flex tw:items-center tw:gap-3">
      <PersonAvatar aria-hidden user={{ name, email: undefined }} size={32} />
      <div>
        <div className="tw:flex tw:items-center tw:gap-2">
          <strong>{name}</strong>
          {isMe ? <Badge color="blue-inverse">You</Badge> : null}
        </div>
        <div className="tw:text-sm tw:text-muted-foreground">{team}</div>
      </div>
    </div>
  )
}

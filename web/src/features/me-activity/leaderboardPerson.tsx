import { Badge } from '@keboola/design'
import { PersonAvatar } from '../../patterns/PersonAvatar'
import { ResourceName } from '../../patterns/ResourceName'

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
    <ResourceName
      mark={<PersonAvatar aria-hidden user={{ name, email: undefined }} size={32} />}
      title={name}
      badge={isMe ? <Badge color="blue-inverse">You</Badge> : undefined}
      meta={<span title={team}>{team}</span>}
    />
  )
}

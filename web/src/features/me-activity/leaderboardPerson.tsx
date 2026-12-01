import { Badge } from '@keboola/design'
import { PersonAvatar } from '../../patterns/PersonAvatar'
import { ResourceName } from '../../patterns/ResourceName'

export function LeaderboardPerson({
  name,
  team,
  isMe,
  enterprise = false,
}: {
  name: string
  team: string
  isMe: boolean
  enterprise?: boolean
}) {
  return (
    <ResourceName
      mark={<PersonAvatar aria-hidden user={{ name, email: undefined }} size={32} />}
      title={name}
      badge={
        isMe || enterprise ? (
          <>
            {isMe ? <Badge color="blue-inverse">You</Badge> : null}
            {enterprise ? <Badge color="purple-inverse">Claude Enterprise</Badge> : null}
          </>
        ) : undefined
      }
      meta={<span title={team}>{team}</span>}
    />
  )
}

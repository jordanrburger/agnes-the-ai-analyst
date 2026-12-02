import type { ReactNode } from 'react'
import { PersonAvatar, ResourceName } from '../../patterns'

export function OwnerName({
  name,
  email,
  id,
  note,
}: {
  name?: string | null
  email?: string | null
  id: string
  note?: ReactNode
}) {
  return (
    <ResourceName
      mark={
        <PersonAvatar
          aria-hidden
          user={{ name: name ?? undefined, email: email ?? '' }}
          size={24}
        />
      }
      title={name || email || id}
      meta={note ?? (name && email ? email : undefined)}
    />
  )
}

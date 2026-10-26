import { AppLink } from '../../patterns'
import { userPath } from './paths'

const UNKNOWN_PERSON = 'Unknown person'

interface PersonNameProps {
  userId: string
  name: string | null | undefined
  isAdmin: boolean
}

export const PersonName = ({ userId, name, isAdmin }: PersonNameProps) =>
  isAdmin && name ? <AppLink href={userPath(userId)}>{name}</AppLink> : (name ?? UNKNOWN_PERSON)

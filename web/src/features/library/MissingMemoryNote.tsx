import { Note } from '../../patterns'
import { missingMemory } from './missingMemory'

export function MissingMemoryNote({
  sectionKeys,
  requested,
  isAdmin,
}: {
  sectionKeys: readonly string[] | undefined
  requested: string | undefined
  isAdmin: boolean
}) {
  const missing = missingMemory(sectionKeys, requested, isAdmin)
  if (!missing) return null
  return (
    <Note tone="neutral" heading={missing.heading} action={missing.action}>
      {missing.body}
    </Note>
  )
}

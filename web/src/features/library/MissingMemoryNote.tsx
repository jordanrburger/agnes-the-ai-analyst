import { Note } from '../../patterns'
import { missingMemory } from './missingMemory'

export function MissingMemoryNote({
  sectionKeys,
  requested,
  isAdmin,
  loadFailed,
}: {
  sectionKeys: readonly string[] | undefined
  requested: string | undefined
  isAdmin: boolean
  loadFailed: boolean
}) {
  const missing = missingMemory(sectionKeys, requested, isAdmin, loadFailed)
  if (!missing) return null
  return (
    <Note tone="neutral" heading={missing.heading} action={missing.action}>
      {missing.body}
    </Note>
  )
}

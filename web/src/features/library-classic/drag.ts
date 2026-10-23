import { fileIdOf, isFolder, isMovable, isPairTarget, sourceIdOf, type Entry } from './types'

export interface Drag {
  key: string
  fileId: string
  sourceId: string
}

export type DropKind = 'move' | 'pair'

export function dragOf(entry: Entry): Drag | null {
  if (!isMovable(entry) || entry.page.ownership === 'shared_with_me') return null
  return { key: entry.key, fileId: fileIdOf(entry), sourceId: sourceIdOf(entry) }
}

export function dropKind(drag: Drag | null, target: Entry): DropKind | null {
  if (!drag) return null
  if (isFolder(target))
    return target.id !== drag.sourceId && target.page.ownership !== 'shared_with_me' ? 'move' : null
  if (isPairTarget(target) && target.key !== drag.key) return 'pair'
  return null
}

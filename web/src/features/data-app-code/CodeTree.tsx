import { useMemo } from 'react'
import { ContentsTree, Note, pluralize, type ContentsItem } from '../../patterns'
import type { CodeEntry } from './api'
import type { CodeSession } from './useCodeSession'

interface Folder {
  folders: Map<string, Folder>
  files: CodeEntry[]
}

function emptyFolder(): Folder {
  return { folders: new Map(), files: [] }
}

function build(
  folder: Folder,
  prefix: string,
  openPath: string,
  open: (path: string) => void,
  unsaved: ReadonlySet<string>,
): ContentsItem[] {
  const folders = [...folder.folders]
    .sort(([a], [b]) => a.localeCompare(b))
    .map(([name, child]): ContentsItem => {
      const id = `${prefix}${name}/`
      const children = build(child, id, openPath, open, unsaved)
      return {
        id,
        label: name,
        children,
        onPath: openPath.startsWith(id),
        changed: hasChange(child, unsaved),
      }
    })
  const files = [...folder.files]
    .sort((a, b) => a.path.localeCompare(b.path))
    .map((entry): ContentsItem => ({
      id: entry.path,
      label: entry.path.slice(entry.path.lastIndexOf('/') + 1),
      current: entry.path === openPath,
      changed: Boolean(entry.status) || unsaved.has(entry.path),
      meta: unsaved.has(entry.path) ? 'Unsaved' : undefined,
      onSelect: () => open(entry.path),
    }))
  return [...folders, ...files]
}

function hasChange(folder: Folder, unsaved: ReadonlySet<string>): boolean {
  return (
    folder.files.some((entry) => Boolean(entry.status) || unsaved.has(entry.path)) ||
    [...folder.folders.values()].some((child) => hasChange(child, unsaved))
  )
}

export function CodeTree({ session }: { session: CodeSession }) {
  const entries = session.tree.data?.entries
  const items = useMemo(() => {
    const root = emptyFolder()
    for (const entry of entries ?? []) {
      const parts = entry.path.split('/')
      let at = root
      for (const part of parts.slice(0, -1)) {
        let next = at.folders.get(part)
        if (!next) {
          next = emptyFolder()
          at.folders.set(part, next)
        }
        at = next
      }
      at.files.push(entry)
    }
    return build(root, '', session.openPath, session.open, new Set(Object.keys(session.buffers)))
  }, [entries, session.openPath, session.open, session.buffers])
  return (
    <div className="tw:flex tw:min-w-0 tw:flex-col tw:gap-3">
      <ContentsTree label="Files" items={items} />
      {session.tree.data?.truncated ? (
        <Note tone="warn">Showing the first {pluralize(entries?.length ?? 0, 'file')}</Note>
      ) : null}
    </div>
  )
}

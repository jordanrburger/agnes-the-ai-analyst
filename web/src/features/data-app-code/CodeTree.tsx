import { useCallback, useMemo, useState, type DragEvent, type ReactNode } from 'react'
import { ConfirmAction, ContentsTree, Note, pluralize, type ContentsItem } from '../../patterns'
import { humanError } from '../../api/errorMessages'
import type { CodeEntry } from './api'
import { AddToDraftDialog, type PlannedUpload } from './AddToDraftDialog'
import { AddMenu, NameDialog, RowMenu, type TreeAction } from './TreeMenus'
import {
  collectDropped,
  describeCommitError,
  pickFiles,
  planUpload,
  type UploadItem,
} from './uploads'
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
  menu: (path: string, isFolder: boolean) => ReactNode,
): ContentsItem[] {
  const folders = [...folder.folders]
    .sort(([a], [b]) => a.localeCompare(b))
    .map(([name, child]): ContentsItem => {
      const id = `${prefix}${name}/`
      const children = build(child, id, openPath, open, unsaved, menu)
      return {
        id,
        label: name,
        children,
        onPath: openPath.startsWith(id),
        changed: hasChange(child, unsaved),
        action: menu(id.slice(0, -1), true),
      }
    })
  const files = [...folder.files]
    .sort((a, b) => a.path.localeCompare(b.path))
    .map((entry): ContentsItem => ({
      id: entry.path,
      label: entry.path.slice(entry.path.lastIndexOf('/') + 1),
      current: entry.path === openPath,
      changed: Boolean(entry.status) || unsaved.has(entry.path),
      meta: unsaved.has(entry.path) ? 'Unsaved' : entry.status === 'D' ? 'Removed' : undefined,
      onSelect: entry.status === 'D' ? undefined : () => open(entry.path),
      action: entry.status === 'D' ? null : menu(entry.path, false),
    }))
  return [...folders, ...files]
}

function hasChange(folder: Folder, unsaved: ReadonlySet<string>): boolean {
  return (
    folder.files.some((entry) => Boolean(entry.status) || unsaved.has(entry.path)) ||
    [...folder.folders.values()].some((child) => hasChange(child, unsaved))
  )
}

function targetFolder(event: DragEvent<HTMLElement>): string {
  const id = (event.target as HTMLElement).closest<HTMLElement>('[data-tree-id]')?.dataset.treeId
  if (!id) return ''
  if (id.endsWith('/')) return id.slice(0, -1)
  const slash = id.lastIndexOf('/')
  return slash < 0 ? '' : id.slice(0, slash)
}

export function CodeTree({
  session,
  onOpened,
  heading = true,
}: {
  session: CodeSession
  onOpened?: () => void
  heading?: boolean
}) {
  const entries = session.tree.data?.entries
  const [action, setAction] = useState<TreeAction | null>(null)
  const [plan, setPlan] = useState<PlannedUpload | null>(null)
  const [dragging, setDragging] = useState(false)
  const live = useMemo(
    () => (entries ?? []).filter((entry) => entry.status !== 'D').map((entry) => entry.path),
    [entries],
  )
  const existing = useMemo(() => new Set(live), [live])
  const limits = session.tree.data?.limits
  const { resetError, open } = session
  const stage = useCallback(
    (target: string, items: UploadItem[]) => {
      if (items.length === 0 || !limits) return
      setPlan(
        planUpload(target, items, existing, {
          file: limits.upload_max_file_bytes,
          total: limits.upload_max_bytes,
          count: limits.upload_max_files,
        }),
      )
    },
    [existing, limits],
  )
  const onAction = useCallback(
    (next: TreeAction) => {
      resetError()
      if (next.kind === 'upload')
        void pickFiles(next.directory).then((items) => stage(next.folder, items))
      else setAction(next)
    },
    [resetError, stage],
  )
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
    return build(
      root,
      '',
      session.openPath,
      (path: string) => {
        open(path)
        onOpened?.()
      },
      new Set(Object.keys(session.buffers)),
      (path, isFolder) =>
        session.editable ? <RowMenu path={path} isFolder={isFolder} onAction={onAction} /> : null,
    )
  }, [entries, session.openPath, open, session.buffers, session.editable, onAction, onOpened])
  const doomed = action?.kind === 'delete' ? action : null
  const doomedFiles = doomed
    ? doomed.isFolder
      ? live.filter((path) => path.startsWith(`${doomed.path}/`))
      : [doomed.path]
    : []
  return (
    <div
      className="tw:flex tw:min-w-0 tw:flex-col tw:gap-3"
      data-dragging={dragging || undefined}
      onDragOver={(event) => {
        if (!session.editable || !event.dataTransfer.types.includes('Files')) return
        event.preventDefault()
        setDragging(true)
      }}
      onDragLeave={() => setDragging(false)}
      onDrop={(event) => {
        if (!session.editable || !event.dataTransfer.types.includes('Files')) return
        event.preventDefault()
        setDragging(false)
        const target = targetFolder(event)
        void collectDropped(event.dataTransfer).then((dropped) => stage(target, dropped))
      }}
    >
      {heading || session.editable ? (
        <div className="tw:flex tw:min-h-8 tw:items-center tw:justify-between tw:gap-2">
          {heading ? (
            <span className="tw:text-sm tw:font-medium tw:text-muted-foreground">Files</span>
          ) : (
            <span />
          )}
          {session.editable ? <AddMenu onAction={onAction} /> : null}
        </div>
      ) : null}
      <ContentsTree label="Files" items={items} collapsed />
      {session.tree.data?.truncated ? (
        <Note tone="warn">Showing the first {pluralize(entries?.length ?? 0, 'file')}</Note>
      ) : null}
      {action && action.kind !== 'delete' && action.kind !== 'upload' ? (
        <NameDialog
          action={action}
          session={session}
          existing={existing}
          onClose={() => setAction(null)}
        />
      ) : null}
      {plan ? (
        <AddToDraftDialog plan={plan} session={session} onClose={() => setPlan(null)} />
      ) : null}
      <ConfirmAction
        open={doomed !== null}
        title={doomed ? `Delete ${doomed.path}${doomed.isFolder ? '/' : ''}?` : 'Delete'}
        body={
          doomed?.isFolder
            ? `This deletes ${pluralize(doomedFiles.length, 'file')} from the draft. Live is not touched until you publish.`
            : 'This deletes the file from the draft. Live is not touched until you publish.'
        }
        confirmLabel="Delete"
        busy={session.saving}
        error={session.saveError ? describeCommitError(session.saveError, humanError) : undefined}
        onCancel={() => setAction(null)}
        onConfirm={() => {
          void session
            .apply(doomedFiles.map((path) => ({ op: 'delete' as const, path })))
            .then((ok) => {
              if (ok) setAction(null)
            })
        }}
      />
    </div>
  )
}

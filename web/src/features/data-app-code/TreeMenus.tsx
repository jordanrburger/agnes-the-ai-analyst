import { Button, Popover, TextInput } from '@keboola/design'
import { PlusIcon } from '@keboola/design/icons'
import { useMutation } from '@tanstack/react-query'
import { useState } from 'react'
import { humanError } from '../../api/errorMessages'
import {
  CodeBlock,
  DialogShell,
  IconButton,
  OverflowMenu,
  type OverflowMenuItem,
  pluralize,
} from '../../patterns'
import { useCopy } from '../../patterns/useCopy'
import { describeCommitError } from './uploads'
import type { CodeSession } from './useCodeSession'

export type TreeAction =
  | { kind: 'new-file'; folder: string }
  | { kind: 'new-folder'; folder: string }
  | { kind: 'rename'; path: string; isFolder: boolean }
  | { kind: 'delete'; path: string; isFolder: boolean }
  | { kind: 'upload'; folder: string; directory: boolean }

const PLACEHOLDER = 'PUSH_ADDRESS'

function cloneCommands(address: string, folder: string, branch: string | null): string {
  return [
    `git clone '${address}'`,
    `cd ${folder}`,
    ...(branch ? [`git checkout ${branch}`] : []),
    'git push',
  ].join('\n')
}

export function CloneButton({ session }: { session: CodeSession }) {
  const [address, setAddress] = useState<string | null>(null)
  const { copy, copied } = useCopy()
  const mint = useMutation({
    mutationFn: () => session.pushAddress(),
    onSuccess: setAddress,
    meta: { errorShownInline: true, success: { inPlace: true } },
  })
  const shown = address ?? PLACEHOLDER
  return (
    <Popover>
      <Popover.Trigger asChild>
        <Button type="button" variant="secondary" size="small">
          Clone…
        </Button>
      </Popover.Trigger>
      <Popover.Content
        align="end"
        aria-label="Clone"
        collisionPadding={16}
        className="tw:w-96 tw:p-4"
      >
        <div className="tw:flex tw:min-w-0 tw:flex-col tw:gap-3">
          <CodeBlock
            code={cloneCommands(shown, session.liveSlug, session.draftBranch)}
            label="Commands to clone"
          />
          <p className="tw:m-0 tw:text-sm">
            Sign in with a personal access token, or get a push address that works for 24 hours and
            only for this app&apos;s repository.
          </p>
          <div className="tw:flex tw:flex-wrap tw:items-center tw:gap-2">
            <Button
              type="button"
              variant="secondary"
              size="small"
              disabled={mint.isPending}
              onClick={() => mint.mutate()}
            >
              {mint.isPending ? 'Getting…' : 'Get push address'}
            </Button>
            {address ? (
              <Button
                type="button"
                variant="secondary"
                size="small"
                onClick={() =>
                  void copy(cloneCommands(address, session.liveSlug, session.draftBranch))
                }
              >
                {copied ? 'Copied' : 'Copy commands'}
              </Button>
            ) : null}
          </div>
          {mint.isError ? (
            <p role="alert" className="tw:m-0 tw:text-sm">
              {humanError(mint.error)}
            </p>
          ) : null}
          <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
            A push to the draft branch shows here and in the preview.
          </p>
        </div>
      </Popover.Content>
    </Popover>
  )
}

export function AddMenu({
  onAction,
  folder = '',
}: {
  onAction: (action: TreeAction) => void
  folder?: string
}) {
  const items: OverflowMenuItem[] = [
    { label: 'New file', onSelect: () => onAction({ kind: 'new-file', folder }) },
    { label: 'New folder', onSelect: () => onAction({ kind: 'new-folder', folder }) },
    {
      label: 'Upload files',
      onSelect: () => onAction({ kind: 'upload', folder, directory: false }),
    },
    {
      label: 'Upload folder',
      onSelect: () => onAction({ kind: 'upload', folder, directory: true }),
    },
  ]
  return (
    <OverflowMenu
      label="Add to the draft"
      items={items}
      trigger={
        <IconButton variant="secondary" size="icon-sm" label="Add to the draft">
          <PlusIcon aria-hidden size={16} />
        </IconButton>
      }
    />
  )
}

export function RowMenu({
  path,
  isFolder,
  onAction,
}: {
  path: string
  isFolder: boolean
  onAction: (action: TreeAction) => void
}) {
  const items: OverflowMenuItem[] = [
    ...(isFolder
      ? [
          { label: 'New file here', onSelect: () => onAction({ kind: 'new-file', folder: path }) },
          {
            label: 'Upload here',
            onSelect: () => onAction({ kind: 'upload', folder: path, directory: false }),
          },
        ]
      : []),
    { label: 'Rename or move', onSelect: () => onAction({ kind: 'rename', path, isFolder }) },
    {
      label: 'Delete',
      danger: true,
      separator: true,
      onSelect: () => onAction({ kind: 'delete', path, isFolder }),
    },
  ]
  return <OverflowMenu label={`Actions for ${path}`} variant="invisible" items={items} />
}

function unsavedEdits(session: CodeSession, action: { path: string; isFolder: boolean }) {
  const unsaved = Object.keys(session.buffers).filter(
    (path) => path === action.path || (action.isFolder && path.startsWith(`${action.path}/`)),
  )
  if (unsaved.length === 0) return undefined
  if (unsaved.length === 1) return `Save or discard your edits to ${unsaved[0]} first.`
  return `Save or discard your edits to ${pluralize(unsaved.length, 'file')} in ${action.path} first.`
}

export function NameDialog({
  action,
  session,
  existing,
  onClose,
}: {
  action: Extract<TreeAction, { kind: 'new-file' | 'new-folder' | 'rename' }>
  session: CodeSession
  existing: ReadonlySet<string>
  onClose: () => void
}) {
  const start =
    action.kind === 'rename'
      ? action.path
      : action.folder
        ? `${action.folder.replace(/\/+$/, '')}/`
        : ''
  const [value, setValue] = useState(start)
  const [tried, setTried] = useState(false)
  const name = value.trim().replace(/^\/+|\/+$/g, '')
  const taken =
    name !== '' && name !== (action.kind === 'rename' ? action.path : '') && existing.has(name)
  const unsavedReason = action.kind === 'rename' ? unsavedEdits(session, action) : undefined
  const title =
    action.kind === 'new-file'
      ? 'New file'
      : action.kind === 'new-folder'
        ? 'New folder'
        : 'Rename or move'
  const submit = async () => {
    if (!name || taken || unsavedReason) return
    setTried(true)
    const ok = await run(name)
    if (ok) onClose()
  }
  const run = (target: string): Promise<boolean> => {
    if (action.kind === 'new-file')
      return session.apply(
        [{ op: 'put', path: target, part: 'p0' }],
        { p0: new Blob([''], { type: 'text/plain' }) },
        target,
      )
    if (action.kind === 'new-folder')
      return session.apply([{ op: 'put', path: `${target}/.gitkeep`, part: 'p0' }], {
        p0: new Blob([''], { type: 'text/plain' }),
      })
    if (!action.isFolder) return session.apply([{ op: 'move', from: action.path, to: target }])
    const prefix = `${action.path}/`
    const moves = [...existing]
      .filter((path) => path.startsWith(prefix))
      .map((path) => ({
        op: 'move' as const,
        from: path,
        to: `${target}/${path.slice(prefix.length)}`,
      }))
    return session.apply(moves)
  }
  return (
    <DialogShell
      open
      title={title}
      onDismiss={onClose}
      dirty={value !== start}
      initialFocusId="code-tree-name"
      error={
        taken
          ? 'A file or folder with this name already exists.'
          : unsavedReason
            ? unsavedReason
            : tried && session.saveError
              ? describeCommitError(session.saveError, humanError)
              : undefined
      }
      actions={
        <>
          <Button variant="invisible" onClick={onClose}>
            Cancel
          </Button>
          <Button
            variant="primary"
            isLoading={session.saving}
            disabled={!name || taken || Boolean(unsavedReason) || session.saving}
            disabledReason={!name ? 'Enter a name.' : taken ? 'This name is taken.' : unsavedReason}
            onClick={() => void submit()}
          >
            {action.kind === 'rename' ? 'Rename' : 'Create'}
          </Button>
        </>
      }
    >
      <TextInput
        id="code-tree-name"
        aria-label={action.kind === 'new-folder' ? 'Folder path' : 'File path'}
        value={value}
        onValueChange={setValue}
        onKeyDown={(event) => {
          if (event.key === 'Enter') void submit()
        }}
      />
    </DialogShell>
  )
}

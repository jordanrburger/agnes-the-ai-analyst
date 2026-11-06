import { Button, FormGroup, Label, TextInput } from '@keboola/design'
import { useId, useState } from 'react'
import { GroupHeading, ListRow, Note } from '../../patterns'
import { DialogShell } from '../../patterns/DialogShell'
import { errorCode, isNetworkError, readableError, type DraftPage, type EditorApi } from './api'

export interface DraftRow {
  id: string
  title: string
}

export function draftRows(
  pages: readonly DraftPage[] | undefined,
  current: { id: string; title: string },
): DraftRow[] {
  return [...(pages ?? [])]
    .sort((a, b) => a.position - b.position)
    .map((page) => ({
      id: page.id,
      title: (page.id === current.id ? current.title : page.title).trim() || 'Untitled page',
    }))
}

export function DraftPageRows({
  rows,
  currentId,
  busy,
  heading,
  onOpen,
}: {
  rows: readonly DraftRow[]
  currentId: string
  busy: boolean
  heading?: string
  onOpen: (id: string) => void
}) {
  return (
    <>
      {heading && <GroupHeading label={heading} count={rows.length} />}
      {rows.map((row) => (
        <ListRow
          key={row.id}
          title={row.title}
          selected={row.id === currentId}
          disabled={busy}
          onClick={() => row.id !== currentId && onOpen(row.id)}
        />
      ))}
    </>
  )
}

export function DraftPagesPanel({
  api,
  rootId,
  currentId,
  rows,
  busy,
  beforeCreate,
  onCreated,
  onRefresh,
  onOpen,
}: {
  api: EditorApi
  rootId: string
  currentId: string
  rows: readonly DraftRow[]
  busy: boolean
  beforeCreate: () => Promise<boolean>
  onCreated: (made: { id: string; title: string }) => Promise<boolean>
  onRefresh: () => Promise<unknown>
  onOpen: (id: string) => void
}) {
  const titleId = useId()
  const [creating, setCreating] = useState(false)
  const [title, setTitle] = useState('')
  const [pending, setPending] = useState(false)
  const [problem, setProblem] = useState<string | null>(null)
  const [unopened, setUnopened] = useState<{ id: string; title: string } | null>(null)
  const [pagesOff, setPagesOff] = useState(false)

  const finish = async (made: { id: string; title: string }) => {
    setCreating(false)
    setTitle('')
    const opened = await onCreated({ id: made.id, title: made.title })
    setUnopened(opened ? null : { id: made.id, title: made.title })
  }

  const create = async () => {
    const name = title.trim()
    if (!name || pending) return
    setPending(true)
    setProblem(null)
    try {
      if (!(await beforeCreate())) {
        setProblem('Your latest changes are not saved yet. Try again in a moment.')
        return
      }
      try {
        const made = await api.create({ parent_working_copy_id: rootId, title: name })
        await finish({ id: made.id, title: made.title })
      } catch (error) {
        if (errorCode(error) === 'artifact_knowledge_spaces_disabled') {
          setPagesOff(true)
          setProblem(readableError(error, 'Pages are turned off'))
          return
        }
        if (!isNetworkError(error)) throw error
        await onRefresh().catch(() => undefined)
        setProblem(
          'We could not confirm that the page was created. Check the list of pages before you create it again.',
        )
      }
    } catch (error) {
      setProblem(readableError(error, 'Could not create the page'))
    } finally {
      setPending(false)
    }
  }

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
      <ListRow
        title="Homepage"
        selected={currentId === rootId}
        disabled={busy}
        onClick={() => currentId !== rootId && onOpen(rootId)}
      />
      <GroupHeading label="Draft pages" count={rows.length} />
      <DraftPageRows rows={rows} currentId={currentId} busy={busy} onOpen={onOpen} />
      {rows.length === 0 && (
        <Note tone="neutral">
          This document has only its homepage. Choose New page to add another page.
        </Note>
      )}
      {unopened && (
        <Note
          tone="warn"
          action={{
            label: 'Open it',
            onClick: () => {
              onOpen(unopened.id)
              setUnopened(null)
            },
          }}
        >
          “{unopened.title}” was created but did not open.
        </Note>
      )}
      <div>
        <Button
          type="button"
          variant="secondary"
          size="small"
          disabled={busy}
          disabledReason={pagesOff ? 'Pages are turned off on this instance.' : undefined}
          onClick={() => {
            setProblem(null)
            setCreating(true)
          }}
        >
          New page
        </Button>
      </div>
      {creating && (
        <DialogShell
          open
          title="New page"
          body="The page stays a draft. It is published together with the document."
          initialFocusId={titleId}
          error={problem ?? undefined}
          onDismiss={() => !pending && setCreating(false)}
          actions={
            <>
              <Button
                type="button"
                variant="invisible"
                disabled={pending}
                onClick={() => setCreating(false)}
              >
                Cancel
              </Button>
              <Button
                type="button"
                variant="primary"
                disabled={pending}
                disabledReason={title.trim() ? undefined : 'Write a title first.'}
                onClick={() => void create()}
              >
                {pending ? 'Creating…' : 'Create page'}
              </Button>
            </>
          }
        >
          <FormGroup>
            <Label htmlFor={titleId}>Title</Label>
            <TextInput
              id={titleId}
              value={title}
              maxLength={500}
              autoComplete="off"
              onValueChange={setTitle}
            />
          </FormGroup>
        </DialogShell>
      )}
    </div>
  )
}

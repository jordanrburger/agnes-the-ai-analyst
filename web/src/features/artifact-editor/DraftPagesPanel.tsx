import { Button, FormGroup, Label, TextInput } from '@keboola/design'
import { useId, useState } from 'react'
import { GroupHeading, ListRow, Note } from '../../patterns'
import { DialogShell } from '../../patterns/DialogShell'
import { readableError, type DraftPage, type EditorApi } from './api'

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
          sub="Draft"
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
  onOpen,
}: {
  api: EditorApi
  rootId: string
  currentId: string
  rows: readonly DraftRow[]
  busy: boolean
  onOpen: (id: string) => void
}) {
  const titleId = useId()
  const [creating, setCreating] = useState(false)
  const [title, setTitle] = useState('')
  const [pending, setPending] = useState(false)
  const [problem, setProblem] = useState<string | null>(null)

  const create = async () => {
    const name = title.trim()
    if (!name || pending) return
    setPending(true)
    setProblem(null)
    try {
      const made = await api.create({ parent_working_copy_id: rootId, title: name })
      setCreating(false)
      setTitle('')
      onOpen(made.id)
    } catch (error) {
      setProblem(readableError(error, 'Could not create the page'))
    } finally {
      setPending(false)
    }
  }

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
      <GroupHeading label="Pages" count={rows.length + 1} />
      <ListRow
        title="Homepage"
        sub="Draft"
        selected={currentId === rootId}
        disabled={busy}
        onClick={() => currentId !== rootId && onOpen(rootId)}
      />
      <DraftPageRows rows={rows} currentId={currentId} busy={busy} onOpen={onOpen} />
      {rows.length === 0 && (
        <Note tone="neutral">
          This document has only its homepage. Choose New page to add another page.
        </Note>
      )}
      <div>
        <Button
          type="button"
          variant="secondary"
          size="small"
          disabled={busy}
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

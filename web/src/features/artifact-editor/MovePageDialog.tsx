import { Button, FormGroup, Label, Select } from '@keboola/design'
import { useId, useState } from 'react'
import { DialogShell } from '../../patterns/DialogShell'
import { readableError, type EditorApi, type PageItem } from './api'
import { descendantIds, positionItems, siblingsOf } from './pageTree'

const TOP = 'top'

export function MovePageDialog({
  api,
  artifactId,
  page,
  pages,
  onDone,
  onCancel,
}: {
  api: EditorApi
  artifactId: string
  page: PageItem
  pages: readonly PageItem[]
  onDone: () => Promise<unknown>
  onCancel: () => void
}) {
  const parentId = useId()
  const positionId = useId()
  const [parent, setParent] = useState(page.parent_page_id ?? TOP)
  const [position, setPosition] = useState<string | null>(null)
  const [pending, setPending] = useState(false)
  const [problem, setProblem] = useState<string | null>(null)
  const blocked = descendantIds(pages, page.id)
  const parents = pages.filter((row) => !blocked.has(row.id) && row.head_version != null)
  const siblings = siblingsOf(pages, parent === TOP ? null : parent, page.id)
  const items = positionItems(siblings)
  const sameParent = (page.parent_page_id ?? TOP) === parent
  const startIndex = pages
    .filter((row) => (row.parent_page_id ?? null) === (page.parent_page_id ?? null))
    .findIndex((row) => row.id === page.id)
  const chosen = position ?? String(sameParent ? Math.max(0, startIndex) : siblings.length)

  const move = async () => {
    if (pending) return
    setPending(true)
    setProblem(null)
    try {
      await api.movePage(artifactId, page.id, {
        parent_page_id: parent === TOP ? null : parent,
        position: Number(chosen),
      })
    } catch (error) {
      setProblem(readableError(error, 'The page was not moved.'))
      setPending(false)
      return
    }
    await onDone().catch(() => undefined)
    setPending(false)
    onCancel()
  }

  return (
    <DialogShell
      open
      title={`Move ${page.title}`}
      body="Choose the page it sits under and where it goes among that page's subpages."
      error={problem ?? undefined}
      initialFocusId={parentId}
      onDismiss={() => !pending && onCancel()}
      actions={
        <>
          <Button type="button" variant="invisible" disabled={pending} onClick={onCancel}>
            Cancel
          </Button>
          <Button type="button" variant="primary" disabled={pending} onClick={() => void move()}>
            {pending ? 'Moving…' : 'Move page'}
          </Button>
        </>
      }
    >
      <FormGroup>
        <Label htmlFor={parentId}>Under</Label>
        <Select
          id={parentId}
          value={parent}
          disabled={pending}
          items={[
            { value: TOP, label: 'Top level' },
            ...parents.map((row) => ({ value: row.id, label: row.title })),
          ]}
          onValueChange={(value) => {
            if (!value) return
            setParent(value)
            setPosition(null)
          }}
        />
      </FormGroup>
      <FormGroup>
        <Label htmlFor={positionId}>Position</Label>
        <Select
          id={positionId}
          value={chosen}
          disabled={pending}
          items={items}
          onValueChange={(value) => value && setPosition(value)}
        />
      </FormGroup>
    </DialogShell>
  )
}

import { Button, FormGroup, Label, Select } from '@keboola/design'
import { useId, useState } from 'react'
import { DialogShell } from '../../patterns/DialogShell'
import { isNetworkError, readableError, type EditorApi, type PageItem } from './api'
import { ParentSelect, TOP_LEVEL } from './ParentSelect'
import { positionItems, siblingsOf } from './pageTree'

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
  const positionId = useId()
  const [parent, setParent] = useState(page.parent_page_id ?? TOP_LEVEL)
  const [position, setPosition] = useState<string | null>(null)
  const [pending, setPending] = useState(false)
  const [problem, setProblem] = useState<string | null>(null)
  const [moved, setMoved] = useState(false)
  const siblings = siblingsOf(pages, parent === TOP_LEVEL ? null : parent, page.id)
  const items = positionItems(siblings)
  const sameParent = (page.parent_page_id ?? TOP_LEVEL) === parent
  const startIndex = pages
    .filter((row) => (row.parent_page_id ?? null) === (page.parent_page_id ?? null))
    .findIndex((row) => row.id === page.id)
  const chosen = position ?? String(sameParent ? Math.max(0, startIndex) : siblings.length)

  const refresh = async () => {
    setPending(true)
    try {
      await onDone()
    } catch {
      setProblem('The page list did not refresh. Try again to see the current order.')
      setPending(false)
      return false
    }
    setPending(false)
    return true
  }

  const move = async () => {
    if (pending) return
    if (moved) {
      if (await refresh()) onCancel()
      return
    }
    setPending(true)
    setProblem(null)
    try {
      await api.movePage(artifactId, page.id, {
        parent_page_id: parent === TOP_LEVEL ? null : parent,
        position: Number(chosen),
      })
    } catch (error) {
      const message = isNetworkError(error)
        ? 'The move could not be confirmed. Check the refreshed page list before trying again.'
        : readableError(error, 'The page was not moved.')
      const refreshed = await refresh()
      if (!refreshed) setMoved(true)
      setProblem(
        refreshed
          ? message
          : `${message} The page list could not be refreshed. Refresh it before trying again.`,
      )
      return
    }
    setMoved(true)
    if (await refresh()) onCancel()
  }

  return (
    <DialogShell
      open
      title={`Move ${page.title}`}
      body="Choose the page it sits under and where it goes among that page's subpages."
      error={problem ?? undefined}
      onDismiss={() => !pending && onCancel()}
      actions={
        <>
          <Button type="button" variant="invisible" disabled={pending} onClick={onCancel}>
            {moved ? 'Close' : 'Cancel'}
          </Button>
          <Button type="button" variant="primary" disabled={pending} onClick={() => void move()}>
            {pending ? 'Moving…' : moved ? 'Refresh the list' : 'Move page'}
          </Button>
        </>
      }
    >
      <ParentSelect
        pages={pages}
        movedId={page.id}
        value={parent}
        disabled={pending || moved}
        onChange={(value) => {
          setParent(value)
          setPosition(null)
        }}
      />
      <FormGroup>
        <Label htmlFor={positionId}>Position</Label>
        <Select
          id={positionId}
          value={chosen}
          disabled={pending || moved}
          items={items}
          onValueChange={(value) => value && setPosition(value)}
        />
      </FormGroup>
    </DialogShell>
  )
}

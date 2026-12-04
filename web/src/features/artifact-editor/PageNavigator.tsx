import { Button, FormGroup, Label, TextInput } from '@keboola/design'
import { useRouteContext } from '@tanstack/react-router'
import { useId, useState, type ReactNode } from 'react'
import { GroupHeading, ListRow, ListSearch, Note, StateView } from '../../patterns'
import { matchesAllTerms, QUICK_FILTER_THRESHOLD } from '../../patterns/quickFilter'
import { DialogShell } from '../../patterns/DialogShell'
import { useBrand } from '../../brand'
import { isNetworkError, type EditorApi, type PageItem } from './api'
import { creationWarning, draftKey, liveSubpages, type SwitchResult } from './pages'
import { MovePageDialog } from './MovePageDialog'
import { ParentSelect, TOP_LEVEL } from './ParentSelect'
import { pageDepths } from './pageTree'
import { TreeIndent } from './TreeIndent'
import { editChatPath } from './RefusedView'

export function PageNavigator({
  api,
  artifactId,
  currentPageId,
  pages,
  drafts,
  locked,
  treeEnabled = false,
  busy,
  refreshPages,
  onOpen,
  onCreated,
  extra,
  listless = false,
  newLabel = 'New page',
  moving: movingProp,
  onMovingChange,
}: {
  api: EditorApi
  artifactId: string
  currentPageId: string | null
  pages: readonly PageItem[]
  drafts: ReadonlySet<string> | undefined
  locked: boolean
  treeEnabled?: boolean
  busy: boolean
  refreshPages: () => Promise<unknown>
  onOpen: (pageId: string | null) => Promise<SwitchResult>
  onCreated: (page: { id: string; title: string }) => Promise<unknown>
  extra?: ReactNode
  listless?: boolean
  newLabel?: string
  moving?: PageItem | null
  onMovingChange?: (page: PageItem | null) => void
}) {
  const template = useRouteContext({ from: '__root__' }).bootstrap.artifacts?.edit_prompt
  const brand = useBrand()
  const titleId = useId()
  const [creating, setCreating] = useState(false)
  const [title, setTitle] = useState('')
  const [pending, setPending] = useState(false)
  const [problem, setProblem] = useState<string | null>(null)
  const [openProblem, setOpenProblem] = useState<Extract<SwitchResult, { ok: false }> | null>(null)
  const [term, setTerm] = useState('')
  const [parentChoice, setParentChoice] = useState('')
  const [ownMoving, setOwnMoving] = useState<PageItem | null>(null)
  const moving = movingProp !== undefined ? movingProp : ownMoving
  const setMoving = onMovingChange ?? setOwnMoving
  const subpages = liveSubpages(pages)
  const depths = treeEnabled ? pageDepths(subpages) : null
  const shown = subpages.filter((page) => matchesAllTerms(page.title, term))
  const marked = (pageId: string | null) =>
    pageId === currentPageId || drafts?.has(draftKey(pageId)) === true

  const open = async (pageId: string | null, name?: string) => {
    setOpenProblem(null)
    const result = await onOpen(pageId)
    if (!result.ok)
      setOpenProblem({ ...result, message: name ? `${name}: ${result.message}` : result.message })
    return result
  }

  const create = async () => {
    const name = title.trim()
    if (!name || pending) return
    setPending(true)
    setProblem(null)
    let page: PageItem
    try {
      page = await api.createPage(artifactId, {
        title: name,
        markdown: `# ${name}\n`,
        ...(parentChoice ? { parent_page_id: parentChoice } : {}),
      })
    } catch (error) {
      if (isNetworkError(error)) await refreshPages().catch(() => undefined)
      setProblem(creationWarning(error))
      setPending(false)
      return
    }
    setCreating(false)
    setTitle('')
    setParentChoice('')
    setPending(false)
    await onCreated({ id: page.id, title: page.title })
  }

  const handoff = openProblem?.handoff
  const askHref =
    handoff && template
      ? editChatPath(
          template,
          pages.find((page) => page.id === handoff.pageId)?.title ?? '',
          handoff.artifactId,
          handoff.pageId,
        )
      : null

  return (
    <div className="tw:flex tw:flex-col tw:gap-2">
      {!listless && (
        <>
          <GroupHeading label="Pages" count={subpages.length + 1} />
          <ListRow
            title="Homepage"
            sub={marked(null) ? 'Draft' : undefined}
            selected={currentPageId === null}
            disabled={busy}
            onClick={() => currentPageId !== null && void open(null)}
          />
          {subpages.length > QUICK_FILTER_THRESHOLD && (
            <ListSearch
              count={subpages.length}
              noun={{ one: 'page', other: 'pages' }}
              value={term}
              onChange={setTerm}
            />
          )}
          {shown.length === 0 && subpages.length > 0 && (
            <Note tone="neutral">No page matches. Clear the search to see them all.</Note>
          )}
          {shown.map((page) => {
            const markdown = page.source_type === 'markdown'
            const row = (
              <ListRow
                key={page.id}
                title={page.title}
                sub={
                  !markdown
                    ? `HTML page, edited with ${brand.full}`
                    : marked(page.id)
                      ? 'Draft'
                      : undefined
                }
                muted={!markdown}
                selected={currentPageId === page.id}
                disabled={busy || !markdown}
                action={
                  treeEnabled ? (
                    <Button
                      type="button"
                      variant="invisible"
                      size="small"
                      disabled={busy}
                      aria-label={`Move ${page.title}`}
                      onClick={() => setMoving(page)}
                    >
                      Move
                    </Button>
                  ) : undefined
                }
                onClick={() => currentPageId !== page.id && void open(page.id, page.title)}
              />
            )
            const depth = depths?.get(page.id) ?? 0
            return (
              <TreeIndent key={page.id} depth={depth}>
                {row}
              </TreeIndent>
            )
          })}
          {subpages.length === 0 && (
            <StateView
              state="empty"
              message="This artifact has no other pages yet. Choose New page to add one."
            />
          )}
        </>
      )}
      {extra}
      {openProblem && (
        <Note
          tone="warn"
          action={
            askHref
              ? { label: `Edit with ${brand.full}`, onClick: () => window.location.assign(askHref) }
              : undefined
          }
        >
          {openProblem.message}
        </Note>
      )}
      <div>
        <Button
          type="button"
          variant="secondary"
          size="small"
          disabled={busy}
          disabledReason={locked ? 'This page is read-only.' : undefined}
          onClick={() => {
            setProblem(null)
            setCreating(true)
          }}
        >
          {newLabel}
        </Button>
      </div>
      {moving && (
        <MovePageDialog
          api={api}
          artifactId={artifactId}
          page={moving}
          pages={subpages}
          onDone={refreshPages}
          onCancel={() => setMoving(null)}
        />
      )}
      {creating && (
        <DialogShell
          open
          title="New page"
          body="The page is published as soon as you create it, so readers see it right away. Rename it later by editing its first heading and publishing."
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
                {pending ? 'Creating…' : 'Create and publish page'}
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
          {treeEnabled && (
            <ParentSelect
              pages={subpages}
              movedId={null}
              value={parentChoice || TOP_LEVEL}
              disabled={pending}
              onChange={(value) => setParentChoice(value === TOP_LEVEL ? '' : value)}
            />
          )}
        </DialogShell>
      )}
    </div>
  )
}

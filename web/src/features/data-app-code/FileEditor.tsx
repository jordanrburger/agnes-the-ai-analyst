import { Button, ButtonInline } from '@keboola/design'
import { CatchBoundary } from '@tanstack/react-router'
import { FolderIcon } from '@keboola/design/icons'
import { lazy, Suspense, useEffect, useRef, useState, type RefObject } from 'react'
import {
  ConfirmAction,
  Note,
  OverflowMenu,
  Segmented,
  StateView,
  formatBytes,
  type OverflowMenuItem,
} from '../../patterns'
import { humanError } from '../../api/errorMessages'
import type { AskContext } from '../../patterns/askContext'
import { CompareSelect } from './CompareSelect'
import { languageFor } from './languageFor'
import { toLf } from './lineEndings'
import { askId, askLabel, pickedLines, type PickedLines } from './selectionLines'
import type { CodeSession } from './useCodeSession'
import { useBrand } from '../../brand'

const CodeEditor = lazy(() =>
  import('@keboola/design/editors').then((module) => ({ default: module.CodeEditor })),
)

const editorResetKey = () => 'code-editor'
const EditorLoadFailed = () => (
  <StateView
    state="failed"
    message="The editor could not load."
    size="inline"
    action={
      <ButtonInline type="button" onClick={() => window.location.reload()}>
        Reload page
      </ButtonInline>
    }
  />
)

function useEditorSelection(
  host: RefObject<HTMLDivElement | null>,
  fileText: string,
  enabled: boolean,
) {
  const [picked, setPicked] = useState<PickedLines | null>(null)
  useEffect(() => {
    if (!enabled) {
      setPicked(null)
      return
    }
    const read = () => {
      const node = host.current
      const selection = window.getSelection()
      if (!node || !selection || selection.rangeCount === 0 || selection.isCollapsed) {
        setPicked((current) => (current === null ? current : null))
        return
      }
      const range = selection.getRangeAt(0)
      if (!node.contains(range.commonAncestorContainer)) return
      const start = range.startContainer
      const startLine = (start instanceof Element ? start : start.parentElement)?.closest(
        '.cm-line',
      )
      setPicked(pickedLines(fileText, selection.toString(), startLine?.textContent ?? null))
    }
    document.addEventListener('selectionchange', read)
    return () => document.removeEventListener('selectionchange', read)
  }, [host, fileText, enabled])
  return picked
}

export function FileEditor({
  session,
  onAsk,
  onShowFiles,
}: {
  session: CodeSession
  onAsk?: (context: AskContext) => void
  onShowFiles?: () => void
}) {
  const brand = useBrand()
  const { file, openPath } = session
  const [reverting, setReverting] = useState(false)
  const host = useRef<HTMLDivElement | null>(null)
  const picked = useEditorSelection(
    host,
    session.buffers[openPath] ?? toLf(file.data?.text ?? ''),
    Boolean(onAsk) && session.viewing.kind === 'mine',
  )
  const opened = file.data
  const status = session.tree.data?.entries.find((entry) => entry.path === openPath)?.status
  const editableText = Boolean(opened && !opened.binary && !opened.too_large)
  const canCompare = editableText && status === 'M'
  const unsaved = openPath in session.buffers
  const canRevert =
    session.editable &&
    canCompare &&
    session.compare.ref === '' &&
    Boolean(session.tree.data?.base_sha)
  const fileActions: OverflowMenuItem[] = [
    ...(unsaved
      ? [{ label: 'Discard edits to this file', onSelect: () => session.discard(openPath) }]
      : []),
    ...(canRevert
      ? [{ label: 'Revert file', danger: true, onSelect: () => setReverting(true) }]
      : []),
  ]
  const saveCount = Object.keys(session.buffers).length
  return (
    <div
      ref={host}
      className="tw:flex tw:h-full tw:min-h-0 tw:min-w-0 tw:flex-col"
      onKeyDownCapture={(event) => {
        if (!session.editable || event.key.toLowerCase() !== 's') return
        if (!event.metaKey && !event.ctrlKey) return
        event.preventDefault()
        if (session.dirty && !session.saving) void session.save()
      }}
    >
      <div className="tw:flex tw:min-h-12 tw:flex-wrap tw:items-center tw:gap-2 tw:border-b tw:border-border tw:px-3 tw:py-2">
        {onShowFiles ? (
          <Button variant="invisible" size="small" onClick={onShowFiles}>
            <FolderIcon aria-hidden size={16} />
            Files
          </Button>
        ) : null}
        {openPath ? (
          <span className="tw:min-w-0 tw:truncate tw:font-mono tw:text-sm" title={openPath}>
            {openPath}
          </span>
        ) : null}
        {unsaved ? (
          <span className="tw:shrink-0 tw:text-sm tw:text-muted-foreground">
            Unsaved changes ⌘S
          </span>
        ) : null}
        <div className="tw:ml-auto tw:flex tw:flex-wrap tw:items-center tw:justify-end tw:gap-2">
          {session.showDiff ? <CompareSelect session={session} /> : null}
          {canCompare ? (
            <Segmented
              type="single"
              size="small"
              aria-label="Show the file"
              value={session.showDiff ? 'diff' : 'plain'}
              onValueChange={(value) => {
                if (value) session.setShowDiff(value === 'diff')
              }}
            >
              <Segmented.Item value="plain">File</Segmented.Item>
              <Segmented.Item value="diff">Changes in this file</Segmented.Item>
            </Segmented>
          ) : null}
          {picked && onAsk && session.viewing.kind === 'mine' && session.tree.data ? (
            <Button
              variant="secondary"
              size="small"
              onMouseDown={(event) => event.preventDefault()}
              onClick={() =>
                onAsk({
                  kind: 'code',
                  label: askLabel(openPath, picked),
                  id: askId(session.slug, session.tree.data?.sha ?? '', openPath, picked),
                })
              }
            >
              Add to {brand.full} context
            </Button>
          ) : null}
          {session.editable && fileActions.length > 0 ? (
            <OverflowMenu
              label={`Actions for the open file ${openPath}`}
              variant="invisible"
              items={fileActions}
            />
          ) : null}
          {session.editable ? (
            <Button
              variant="primary"
              size="small"
              isLoading={session.saving}
              disabled={!session.dirty || session.saving}
              disabledReason={session.dirty ? undefined : 'Nothing to save yet.'}
              onClick={() => void session.save()}
            >
              {session.dirty && saveCount > 1 ? `Save ${saveCount} files` : 'Save'}
            </Button>
          ) : null}
        </div>
      </div>
      <div className="tw:min-h-0 tw:min-w-0 tw:flex-1 tw:overflow-auto tw:bg-background">
        <EditorBody session={session} />
      </div>
      <ConfirmAction
        open={reverting}
        title={`Revert ${openPath}?`}
        body="The file goes back to the live version this draft builds on, from when it started or was last updated from live. Your edits to it are lost."
        confirmLabel="Revert file"
        busy={session.saving}
        onCancel={() => setReverting(false)}
        onConfirm={() => {
          void session.revertFile(openPath).then(() => setReverting(false))
        }}
      />
    </div>
  )
}

function EditorBody({ session }: { session: CodeSession }) {
  const { file, baseFile, openPath } = session
  if (!openPath)
    return <StateView state="empty" size="inline" message="This app has no files yet." />
  if (file.isPending) return <StateView state="loading" size="inline" message="Opening the file" />
  if (file.isError)
    return (
      <StateView
        state="failed"
        size="inline"
        message={humanError(file.error)}
        action={<Button onClick={() => void file.refetch()}>Try again</Button>}
      />
    )
  const opened = file.data
  if (opened.binary)
    return (
      <Note tone="neutral" heading={openPath}>
        {formatBytes(opened.size)}. Binary file. It is kept as it is and can&apos;t be edited in the
        browser.
      </Note>
    )
  if (opened.too_large)
    return (
      <Note tone="neutral" heading={openPath}>
        {formatBytes(opened.size)}. This file is too large to open in the browser
        {session.tree.data
          ? `; the limit is ${formatBytes(session.tree.data.limits.open_max_bytes)}`
          : ''}
        .
      </Note>
    )
  const status = session.tree.data?.entries.find((entry) => entry.path === openPath)?.status
  const canCompare = status === 'M'
  const text = session.buffers[openPath] ?? toLf(opened.text ?? '')
  return (
    <CatchBoundary getResetKey={editorResetKey} errorComponent={EditorLoadFailed}>
      <Suspense fallback={<StateView state="loading" message="Loading editor…" size="inline" />}>
        <CodeEditor
          key={`${openPath}:${session.editorVersion}`}
          value={text}
          previousValue={
            session.showDiff && canCompare && baseFile.data
              ? toLf(baseFile.data.text ?? '')
              : undefined
          }
          mode={languageFor(openPath)}
          {...(session.editable
            ? {
                readOnly: false as const,
                onChange: (next: string) => session.edit(openPath, next),
                inputLocked: session.saving,
              }
            : { readOnly: true as const })}
          ariaLabel={`Code of ${openPath}`}
          withLineNumbers
          withLineWrapping={false}
          withCollapseUnchanged
        />
      </Suspense>
    </CatchBoundary>
  )
}

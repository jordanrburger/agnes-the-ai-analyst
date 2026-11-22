import { Button } from '@keboola/design'
import { CodeEditor } from '@keboola/design/editors'
import { useEffect, useRef, useState, type RefObject } from 'react'
import { ConfirmAction, Note, Segmented, StateView, formatBytes } from '../../patterns'
import { humanError } from '../../api/errorMessages'
import type { AskContext } from '../../patterns/askContext'
import { CompareSelect } from './CompareSelect'
import { languageFor } from './languageFor'
import { toLf } from './lineEndings'
import { askId, askLabel, pickedLines, type PickedLines } from './selectionLines'
import type { CodeSession } from './useCodeSession'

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
}: {
  session: CodeSession
  onAsk?: (context: AskContext) => void
}) {
  const { file, baseFile, openPath } = session
  const [reverting, setReverting] = useState(false)
  const host = useRef<HTMLDivElement | null>(null)
  const picked = useEditorSelection(
    host,
    session.buffers[openPath] ?? toLf(file.data?.text ?? ''),
    Boolean(onAsk) && session.viewing.kind === 'mine',
  )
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
  const unsaved = openPath in session.buffers
  const text = session.buffers[openPath] ?? toLf(opened.text ?? '')
  const canRevert =
    session.editable &&
    canCompare &&
    session.compare.ref === '' &&
    Boolean(session.tree.data?.base_sha)
  return (
    <div
      ref={host}
      className="tw:flex tw:min-w-0 tw:flex-col tw:gap-2"
      onKeyDownCapture={(event) => {
        if (!session.editable || event.key.toLowerCase() !== 's') return
        if (!event.metaKey && !event.ctrlKey) return
        event.preventDefault()
        if (session.dirty && !session.saving) void session.save()
      }}
    >
      {canCompare || session.showDiff || session.editable || picked ? (
        <div className="tw:flex tw:flex-wrap tw:items-center tw:gap-3">
          {canCompare || session.showDiff ? <CompareSelect session={session} /> : null}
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
              Add to Agnes context
            </Button>
          ) : null}
          {session.editable ? (
            <div className="tw:ml-auto tw:flex tw:flex-wrap tw:items-center tw:gap-2">
              {unsaved ? <span className="tw:text-sm">Unsaved changes ⌘S</span> : null}
              {canRevert ? (
                <Button
                  variant="secondary"
                  size="small"
                  disabled={session.saving}
                  onClick={() => setReverting(true)}
                >
                  Revert file
                </Button>
              ) : null}
              <Button
                variant="secondary"
                size="small"
                disabled={!unsaved || session.saving}
                disabledReason={unsaved ? undefined : 'No unsaved edits in this file.'}
                onClick={() => session.discard(openPath)}
              >
                Discard
              </Button>
              <Button
                variant="primary"
                size="small"
                isLoading={session.saving}
                disabled={!session.dirty || session.saving}
                disabledReason={session.dirty ? undefined : 'Nothing to save yet.'}
                onClick={() => void session.save()}
              >
                {session.dirty && Object.keys(session.buffers).length > 1
                  ? `Save ${Object.keys(session.buffers).length} files`
                  : 'Save'}
              </Button>
            </div>
          ) : null}
        </div>
      ) : null}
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
        withCollapseUnchanged
      />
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

import { Button } from '@keboola/design'
import { CodeEditor } from '@keboola/design/editors'
import { useState } from 'react'
import { ConfirmAction, Note, Segmented, StateView, formatBytes } from '../../patterns'
import { humanError } from '../../api/errorMessages'
import { languageFor } from './languageFor'
import type { CodeSession } from './useCodeSession'

export function FileEditor({ session }: { session: CodeSession }) {
  const { file, baseFile, openPath } = session
  const [reverting, setReverting] = useState(false)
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
  const text = session.buffers[openPath] ?? opened.text ?? ''
  const canRevert = session.editable && canCompare && Boolean(session.tree.data?.base_sha)
  return (
    <div
      className="tw:flex tw:min-w-0 tw:flex-col tw:gap-2"
      onKeyDownCapture={(event) => {
        if (!session.editable || event.key.toLowerCase() !== 's') return
        if (!event.metaKey && !event.ctrlKey) return
        event.preventDefault()
        if (session.dirty && !session.saving) void session.save()
      }}
    >
      {canCompare || session.editable ? (
        <div className="tw:flex tw:flex-wrap tw:items-center tw:gap-3">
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
          session.showDiff && canCompare && baseFile.data ? (baseFile.data.text ?? '') : undefined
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
        body="The file goes back to how it was when the draft started. Your edits to it are lost."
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

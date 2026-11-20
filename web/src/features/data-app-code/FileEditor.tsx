import { Button } from '@keboola/design'
import { CodeEditor } from '@keboola/design/editors'
import { Note, Segmented, StateView, formatBytes } from '../../patterns'
import { humanError } from '../../api/errorMessages'
import { languageFor } from './languageFor'
import type { CodeSession } from './useCodeSession'

export function FileEditor({ session }: { session: CodeSession }) {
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
  return (
    <div className="tw:flex tw:min-w-0 tw:flex-col tw:gap-2">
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
      <CodeEditor
        key={openPath}
        value={opened.text ?? ''}
        previousValue={
          session.showDiff && canCompare && baseFile.data ? (baseFile.data.text ?? '') : undefined
        }
        mode={languageFor(openPath)}
        {...(session.editable
          ? { readOnly: false as const, onChange: () => undefined }
          : { readOnly: true as const })}
        ariaLabel={`Code of ${openPath}`}
        withLineNumbers
        withCollapseUnchanged
      />
    </div>
  )
}

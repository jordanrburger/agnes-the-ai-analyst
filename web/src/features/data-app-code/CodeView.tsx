import { Button } from '@keboola/design'
import { Note, StateView } from '../../patterns'
import type { AskContext } from '../../patterns/askContext'
import { humanError } from '../../api/errorMessages'
import { CodeTree } from './CodeTree'
import { FileEditor } from './FileEditor'
import { describeCommitError } from './uploads'
import type { CodeSession } from './useCodeSession'

export function CodeView({
  session,
  onAsk,
}: {
  session: CodeSession
  onAsk?: (context: AskContext) => void
}) {
  if (session.gone)
    return (
      <Note tone="warn" action={{ label: 'Show live', href: `/apps/detail/${session.liveSlug}` }}>
        This draft was published or removed
      </Note>
    )
  if (session.viewGone)
    return (
      <Note
        tone="warn"
        action={{
          label: 'Back to your draft',
          onClick: () => session.setViewing({ kind: 'mine' }),
        }}
      >
        This draft was published or removed
      </Note>
    )
  if (session.tree.isPending)
    return <StateView state="loading" size="inline" message="Loading the files" />
  if (session.tree.isError)
    return (
      <StateView
        state="failed"
        size="inline"
        message={humanError(session.tree.error)}
        action={<Button onClick={() => void session.tree.refetch()}>Try again</Button>}
      />
    )
  const [firstConflict] = session.conflict?.paths ?? []
  return (
    <div className="tw:flex tw:min-w-0 tw:flex-col tw:gap-3">
      {session.notice ? <Note tone="neutral">{session.notice}</Note> : null}
      {session.conflict ? (
        <Note tone="warn" action={{ label: 'Reload', onClick: session.reloadFromServer }}>
          Someone changed {firstConflict ?? 'a file'}
          {session.conflict.paths.length > 1
            ? ` and ${session.conflict.paths.length - 1} more`
            : ''}{' '}
          after you opened it
        </Note>
      ) : null}
      {session.saveError ? (
        <Note tone="danger" heading="Couldn't save">
          {describeCommitError(session.saveError, humanError)}
        </Note>
      ) : null}
      <div className="tw:flex tw:min-w-0 tw:flex-wrap tw:gap-4">
        <div className="tw:min-w-0" style={{ flex: '0 1 16rem', minWidth: 'min(100%, 12rem)' }}>
          <CodeTree session={session} />
        </div>
        <div className="tw:min-w-0" style={{ flex: '999 1 20rem' }}>
          <FileEditor session={session} onAsk={onAsk} />
        </div>
      </div>
    </div>
  )
}

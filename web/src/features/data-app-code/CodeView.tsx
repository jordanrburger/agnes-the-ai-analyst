import { Button } from '@keboola/design'
import { ArrowLeft } from '@keboola/design/icons'
import { useState, type CSSProperties, type ReactNode } from 'react'
import { Note, StateView } from '../../patterns'
import { useElementWidth } from '../../patterns/useElementWidth'
import { useAppDetailPlace } from '../data-app-detail/paths'
import type { AskContext } from '../../patterns/askContext'
import { humanError } from '../../api/errorMessages'
import { CodeTree } from './CodeTree'
import { FileEditor } from './FileEditor'
import type { CodeSession } from './useCodeSession'
import { FileNotes, hasFileNotes } from './WorkspaceNotes'

const NARROW_PX = 640

export const FIXED_HEIGHT: CSSProperties = { height: 'min(72vh, 760px)', minHeight: '24rem' }

export const FRAME: CSSProperties = {
  borderRadius: 'var(--ds-radius-card)',
  background: 'var(--ds-surface)',
  border: '1px solid var(--ds-border-strong)',
}

export const CHROME: CSSProperties = { background: 'var(--ds-surface-sunken)' }

function blockingState(session: CodeSession, livePage: (slug: string) => string): ReactNode {
  if (session.gone)
    return (
      <Note tone="warn" action={{ label: 'Show live', href: livePage(session.liveSlug) }}>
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
  if (session.noCode)
    return (
      <StateView
        state="empty"
        size="inline"
        message={
          session.canEdit
            ? 'No code yet. Push the first version of the app from your computer; Clone… gives the address.'
            : "No code yet. The app's owner pushes the first version from their computer."
        }
      />
    )
  if (session.tree.isError)
    return (
      <StateView
        state="failed"
        size="inline"
        message={humanError(session.tree.error)}
        action={<Button onClick={() => void session.tree.refetch()}>Try again</Button>}
      />
    )
  return null
}

export function CodeView({
  session,
  onAsk,
  fill = false,
  bare = false,
}: {
  session: CodeSession
  onAsk?: (context: AskContext) => void
  fill?: boolean
  bare?: boolean
}) {
  const place = useAppDetailPlace()
  const blocked = blockingState(session, place.page)
  if (blocked) return bare ? <div className="tw:min-h-0 tw:flex-1 tw:p-3">{blocked}</div> : blocked
  return <CodeFrame session={session} onAsk={onAsk} fill={fill} bare={bare} />
}

export function CodeCanvas({
  session,
  onAsk,
}: {
  session: CodeSession
  onAsk?: (context: AskContext) => void
}) {
  const place = useAppDetailPlace()
  return (
    blockingState(session, place.page) ?? (
      <div className="tw:flex tw:h-full tw:min-h-0 tw:min-w-0 tw:flex-col">
        <FileEditor session={session} onAsk={onAsk} />
      </div>
    )
  )
}

function CodeFrame({
  session,
  onAsk,
  fill,
  bare,
}: {
  session: CodeSession
  onAsk?: (context: AskContext) => void
  fill: boolean
  bare: boolean
}) {
  const [frame, setFrame] = useState<HTMLDivElement | null>(null)
  const width = useElementWidth(frame)
  const narrow = width > 0 && width < NARROW_PX
  const [filesOpen, setFilesOpen] = useState(false)
  const showFiles = narrow && (filesOpen || !session.openPath)
  return (
    <div
      className={`tw:flex tw:min-w-0 tw:flex-col${bare ? '' : ' tw:gap-3'}${fill ? ' tw:min-h-0 tw:flex-1' : ''}`}
    >
      {bare && hasFileNotes(session) ? (
        <div className="tw:flex tw:flex-col tw:gap-3 tw:px-3 tw:pt-3">
          <FileNotes session={session} />
        </div>
      ) : bare ? null : (
        <FileNotes session={session} />
      )}
      <div
        ref={setFrame}
        className={`tw:flex tw:min-w-0 tw:overflow-hidden${fill ? ' tw:min-h-0 tw:flex-1' : ''}`}
        style={
          bare ? (fill ? undefined : FIXED_HEIGHT) : fill ? FRAME : { ...FRAME, ...FIXED_HEIGHT }
        }
      >
        {!narrow || showFiles ? (
          <div
            className={`tw:min-h-0 tw:shrink-0 tw:overflow-y-auto tw:p-2${narrow ? ' tw:w-full' : ' tw:w-60 tw:border-r tw:border-border'}`}
            style={CHROME}
          >
            {narrow && session.openPath ? (
              <Button variant="invisible" size="small" onClick={() => setFilesOpen(false)}>
                <ArrowLeft aria-hidden size={16} />
                <span className="tw:min-w-0 tw:truncate" title={session.openPath}>
                  Back to {session.openPath.split('/').pop()}
                </span>
              </Button>
            ) : null}
            <CodeTree session={session} onOpened={() => setFilesOpen(false)} />
          </div>
        ) : null}
        {!showFiles ? (
          <div className="tw:flex tw:min-h-0 tw:min-w-0 tw:flex-1 tw:flex-col">
            <FileEditor
              session={session}
              onAsk={onAsk}
              onShowFiles={narrow ? () => setFilesOpen(true) : undefined}
            />
          </div>
        ) : null}
      </div>
    </div>
  )
}

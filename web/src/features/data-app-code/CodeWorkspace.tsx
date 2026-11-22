import type { ReactNode } from 'react'
import type { AskContext } from '../../patterns/askContext'
import { ChangesView } from './ChangesView'
import { CodeView, FRAME } from './CodeView'
import { DraftSwitcher } from './DraftSwitcher'
import { ConflictPanel, type AskAgnes } from './ConflictPanel'
import { CloneButton } from './TreeMenus'
import type { CodeSession } from './useCodeSession'
import { WorkspaceNotes, hasWorkspaceNotes } from './WorkspaceNotes'

export function CodeWorkspace({
  session,
  view,
  isDraft = false,
  onOpenFile = () => undefined,
  onAsk,
  askAgnes,
  switcher,
  actions,
  notes,
  fill = false,
  framed = false,
}: {
  session: CodeSession
  view: 'code' | 'changes'
  isDraft?: boolean
  onOpenFile?: (path: string) => void
  onAsk?: (context: AskContext) => void
  askAgnes?: AskAgnes
  switcher?: ReactNode
  actions?: ReactNode
  notes?: ReactNode
  fill?: boolean
  framed?: boolean
}) {
  if (session.pendingConflicts) return <ConflictPanel session={session} ask={askAgnes} />
  const toolbar = (
    <div
      className={`tw:flex tw:flex-wrap tw:items-center tw:gap-2${framed ? ' tw:border-b tw:border-border tw:px-3 tw:py-2' : ''}`}
    >
      <DraftSwitcher session={session} />
      {switcher}
      <div className="tw:ml-auto tw:flex tw:flex-wrap tw:items-center tw:gap-2">
        {session.viewing.kind === 'mine' ? <CloneButton session={session} /> : null}
        {actions}
      </div>
    </div>
  )
  const body =
    view === 'code' ? (
      <CodeView session={session} onAsk={onAsk} fill={fill} bare={framed} />
    ) : (
      <div className={framed ? 'tw:p-3' : undefined}>
        <ChangesView session={session} isDraft={isDraft} onOpenFile={onOpenFile} />
      </div>
    )
  if (framed)
    return (
      <div
        className="tw:flex tw:min-w-0 tw:flex-col tw:overflow-hidden tw:border tw:border-border"
        style={FRAME}
      >
        {toolbar}
        {notes || hasWorkspaceNotes(session) ? (
          <div className="tw:flex tw:flex-col tw:gap-3 tw:border-b tw:border-border tw:p-3">
            {notes}
            <WorkspaceNotes session={session} />
          </div>
        ) : null}
        {body}
      </div>
    )
  return (
    <div
      className={`tw:flex tw:min-w-0 tw:flex-col tw:gap-3${fill ? ' tw:min-h-0 tw:flex-1' : ''}`}
    >
      {toolbar}
      {notes}
      <WorkspaceNotes session={session} />
      {body}
    </div>
  )
}

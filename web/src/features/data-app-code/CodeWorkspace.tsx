import type { ReactNode } from 'react'
import type { AskContext } from '../../patterns/askContext'
import { ChangesView } from './ChangesView'
import { CodeView } from './CodeView'
import { DraftSwitcher } from './DraftSwitcher'
import { ConflictPanel, type AskAgnes } from './ConflictPanel'
import { CloneButton } from './TreeMenus'
import type { CodeSession } from './useCodeSession'
import { WorkspaceNotes } from './WorkspaceNotes'

export function CodeWorkspace({
  session,
  view,
  isDraft = false,
  onOpenFile = () => undefined,
  onAsk,
  askAgnes,
  switcher,
  actions,
  fill = false,
}: {
  session: CodeSession
  view: 'code' | 'changes'
  isDraft?: boolean
  onOpenFile?: (path: string) => void
  onAsk?: (context: AskContext) => void
  askAgnes?: AskAgnes
  switcher?: ReactNode
  actions?: ReactNode
  fill?: boolean
}) {
  if (session.pendingConflicts) return <ConflictPanel session={session} ask={askAgnes} />
  return (
    <div
      className={`tw:flex tw:min-w-0 tw:flex-col tw:gap-3${fill ? ' tw:min-h-0 tw:flex-1' : ''}`}
    >
      <div className="tw:flex tw:flex-wrap tw:items-center tw:gap-2">
        <DraftSwitcher session={session} />
        {switcher}
        <div className="tw:ml-auto tw:flex tw:flex-wrap tw:items-center tw:gap-2">
          {session.viewing.kind === 'mine' ? <CloneButton session={session} /> : null}
          {actions}
        </div>
      </div>
      <WorkspaceNotes session={session} />
      {view === 'code' ? (
        <CodeView session={session} onAsk={onAsk} fill={fill} />
      ) : (
        <ChangesView session={session} isDraft={isDraft} onOpenFile={onOpenFile} />
      )}
    </div>
  )
}

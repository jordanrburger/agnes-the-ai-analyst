import type { ReactNode } from 'react'
import type { AskContext } from '../../patterns/askContext'
import { ChangesView } from './ChangesView'
import { CHROME, CodeView, FIXED_HEIGHT, FRAME } from './CodeView'
import { DraftSwitcher } from './DraftSwitcher'
import { ConflictPanel, type AskAgnes } from './ConflictPanel'
import { CloneButton } from './TreeMenus'
import type { CodeSession } from './useCodeSession'
import { WorkspaceNotes, hasWorkspaceNotes } from './WorkspaceNotes'

export function CodeFramed({
  bar,
  band,
  fixed = true,
  children,
}: {
  bar?: ReactNode
  band?: ReactNode
  fixed?: boolean
  children: ReactNode
}) {
  return (
    <div
      className="tw:flex tw:min-w-0 tw:flex-col tw:overflow-hidden"
      style={{ ...FRAME, boxShadow: 'var(--ds-shadow-md)', ...(fixed ? FIXED_HEIGHT : {}) }}
    >
      {bar ? (
        <div
          className="tw:flex tw:shrink-0 tw:flex-wrap tw:items-center tw:gap-2 tw:border-b tw:border-border tw:px-3 tw:py-2"
          style={CHROME}
        >
          {bar}
        </div>
      ) : null}
      {band ? (
        <div className="tw:flex tw:shrink-0 tw:flex-col tw:gap-3 tw:border-b tw:border-border tw:p-3">
          {band}
        </div>
      ) : null}
      <div className="tw:flex tw:min-h-0 tw:flex-1 tw:flex-col">{children}</div>
    </div>
  )
}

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
  const conflicts = session.pendingConflicts ? (
    <ConflictPanel session={session} ask={askAgnes} />
  ) : null
  if (conflicts && !framed) return conflicts
  const bar = (
    <>
      <DraftSwitcher session={session} />
      {switcher}
      <div className="tw:ml-auto tw:flex tw:flex-wrap tw:items-center tw:gap-2">
        <CloneButton session={session} />
        {actions}
      </div>
    </>
  )
  if (framed)
    return (
      <CodeFramed
        bar={bar}
        band={
          notes || hasWorkspaceNotes(session) ? (
            <>
              {notes}
              <WorkspaceNotes session={session} />
            </>
          ) : undefined
        }
      >
        {conflicts ? (
          <div className="tw:min-h-0 tw:flex-1 tw:overflow-y-auto tw:p-3">{conflicts}</div>
        ) : view === 'code' ? (
          <CodeView session={session} onAsk={onAsk} fill bare />
        ) : (
          <div className="tw:min-h-0 tw:flex-1 tw:overflow-y-auto tw:p-3">
            <ChangesView session={session} isDraft={isDraft} onOpenFile={onOpenFile} />
          </div>
        )}
      </CodeFramed>
    )
  return (
    <div
      className={`tw:flex tw:min-w-0 tw:flex-col tw:gap-3${fill ? ' tw:min-h-0 tw:flex-1' : ''}`}
    >
      <div className="tw:flex tw:flex-wrap tw:items-center tw:gap-2">{bar}</div>
      {notes}
      <WorkspaceNotes session={session} />
      {view === 'code' ? (
        <CodeView session={session} onAsk={onAsk} fill={fill} />
      ) : (
        <ChangesView session={session} isDraft={isDraft} onOpenFile={onOpenFile} />
      )}
    </div>
  )
}

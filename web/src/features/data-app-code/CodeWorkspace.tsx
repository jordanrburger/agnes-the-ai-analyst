import { ChangesView } from './ChangesView'
import type { AskContext } from '../../patterns/askContext'
import { CodeView } from './CodeView'
import type { CodeSession } from './useCodeSession'

export function CodeWorkspace({
  session,
  view,
  isDraft = false,
  onOpenFile = () => undefined,
  onAsk,
}: {
  session: CodeSession
  view: 'code' | 'changes'
  isDraft?: boolean
  onOpenFile?: (path: string) => void
  onAsk?: (context: AskContext) => void
}) {
  return view === 'code' ? (
    <CodeView session={session} onAsk={onAsk} />
  ) : (
    <ChangesView session={session} isDraft={isDraft} onOpenFile={onOpenFile} />
  )
}

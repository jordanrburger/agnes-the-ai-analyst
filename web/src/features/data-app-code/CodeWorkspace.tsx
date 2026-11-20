import { ChangesView } from './ChangesView'
import { CodeView } from './CodeView'
import type { CodeSession } from './useCodeSession'

export function CodeWorkspace({
  session,
  view,
  isDraft = false,
  onOpenFile = () => undefined,
}: {
  session: CodeSession
  view: 'code' | 'changes'
  isDraft?: boolean
  onOpenFile?: (path: string) => void
}) {
  return view === 'code' ? (
    <CodeView session={session} />
  ) : (
    <ChangesView session={session} isDraft={isDraft} onOpenFile={onOpenFile} />
  )
}

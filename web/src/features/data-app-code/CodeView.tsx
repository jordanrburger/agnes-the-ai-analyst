import { Button } from '@keboola/design'
import { StateView } from '../../patterns'
import { humanError } from '../../api/errorMessages'
import { CodeTree } from './CodeTree'
import { FileEditor } from './FileEditor'
import type { CodeSession } from './useCodeSession'

export function CodeView({ session }: { session: CodeSession }) {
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
  return (
    <div className="tw:grid tw:min-w-0 tw:gap-4 tw:md:grid-cols-[minmax(12rem,16rem)_minmax(0,1fr)]">
      <CodeTree session={session} />
      <FileEditor session={session} />
    </div>
  )
}

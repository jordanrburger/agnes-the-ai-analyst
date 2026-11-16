import type { AgentIndexRow } from '../agents-list/model'
import { FilesTab, outputCount, useConversationFiles } from '../agent-conversation/FilesTab'
import type { PanelConversation, PanelFileAction } from '../agent-conversation/model'
import { REFRESH_MS } from './model'
import { PanelCard } from './PanelCard'

export function OutputsCard({
  agent,
  sessionId,
  conversation,
}: {
  agent: AgentIndexRow
  sessionId: string | null
  conversation?: PanelConversation & { act: (request: PanelFileAction) => void }
}) {
  const outputs = useConversationFiles(agent, sessionId, REFRESH_MS)
  const count = outputCount(outputs) + (conversation?.artifacts.length ?? 0)
  const failed = [outputs.live, outputs.files, outputs.runs].some(
    (q) => q.isError || (q.errorUpdateCount > 0 && q.data === undefined),
  )
  if (count === 0 && !failed) return null
  return (
    <PanelCard card="outputs" title="Outputs">
      <FilesTab agent={agent} sessionId={sessionId} conversation={conversation} />
    </PanelCard>
  )
}

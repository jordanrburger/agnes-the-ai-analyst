import { Badge } from '@keboola/design'
import { ResourceChip } from '../../patterns/ResourceChip'
import type { ChatApi } from './api'
import { conversionLabel } from './uploadConversion'
import type { UserBlocks } from './userBlocks'
import { useSentConversions } from './useSentConversions'

export const SentAttachments = ({
  blocks,
  echoArtifacts,
  client,
  chatId,
  createdAt,
}: {
  blocks: UserBlocks
  echoArtifacts: readonly string[]
  client: ChatApi
  chatId: string | null
  createdAt: string | undefined
}) => {
  const conversionOf = useSentConversions(client, chatId, blocks.files, createdAt)
  const artifacts = blocks.artifacts.length > 0 ? blocks.artifacts : echoArtifacts
  return (
    <div className="tw:flex tw:flex-wrap tw:gap-1">
      {blocks.run && <ResourceChip kind="data" glyph="flag" name={blocks.run} neutral size="sm" />}
      {artifacts.map((title, i) => (
        <ResourceChip key={`a-${i}`} kind="app" glyph="doc" name={title} neutral size="sm" />
      ))}
      {blocks.files.map((name, i) => {
        const badge = conversionLabel(conversionOf(name))
        return (
          <span key={`f-${i}`} className="tw:inline-flex tw:items-center tw:gap-1">
            <ResourceChip kind="data" glyph="doc" name={name} neutral size="sm" />
            {badge && <Badge>{badge}</Badge>}
          </span>
        )
      })}
    </div>
  )
}

import { ResourceChip } from '../../patterns/ResourceChip'
import type { ChatApi } from './api'
import { askContextHref, askContextResource } from './askContextBlock'
import { ConversionMark } from './ConversionMark'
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
      {blocks.askContext && (
        <span className="tw:inline-flex tw:items-center tw:gap-1 tw:text-xs tw:text-muted-foreground">
          About
          <ResourceChip
            kind={askContextResource(blocks.askContext.kind)}
            name={blocks.askContext.label}
            href={askContextHref(blocks.askContext) || undefined}
            title={`Asked from this ${blocks.askContext.kind}`}
            neutral
            size="sm"
          />
        </span>
      )}
      {blocks.run && <ResourceChip kind="data" glyph="flag" name={blocks.run} neutral size="sm" />}
      {blocks.about && (
        <span className="tw:inline-flex tw:items-center tw:gap-1 tw:text-xs tw:text-muted-foreground">
          About
          <ResourceChip
            kind="data"
            glyph="connection"
            name={blocks.about.label}
            href={blocks.about.url ?? undefined}
            title={
              blocks.about.kind === 'meeting'
                ? 'Asked about this meeting'
                : 'Asked about this issue'
            }
            neutral
            size="sm"
          />
        </span>
      )}
      {artifacts.map((title, i) => (
        <ResourceChip key={`a-${i}`} kind="app" glyph="doc" name={title} neutral size="sm" />
      ))}
      {blocks.files.map((name, i) => {
        return (
          <span key={`f-${i}`} className="tw:inline-flex tw:items-center tw:gap-1">
            <ResourceChip kind="data" glyph="doc" name={name} neutral size="sm" />
            <ConversionMark status={conversionOf(name)} />
          </span>
        )
      })}
    </div>
  )
}

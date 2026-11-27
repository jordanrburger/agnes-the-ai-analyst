import { ContextChip } from '@keboola/design'
import { ResourceChip } from '../../patterns/ResourceChip'
import { askContextHref, askContextResource } from './askContextBlock'
import { DAY_CHIP_TITLE } from './dayContext'
import type { UserBlocks } from './userBlocks'

export const SentAttachments = ({
  blocks,
  echoArtifacts,
}: {
  blocks: UserBlocks
  echoArtifacts: readonly string[]
}) => {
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
      {blocks.view && <ContextChip label={blocks.view.title} excerpt={blocks.view.state} />}
      {blocks.run && <ResourceChip kind="data" glyph="flag" name={blocks.run} neutral size="sm" />}
      {blocks.about && (
        <span className="tw:inline-flex tw:items-center tw:gap-1 tw:text-xs tw:text-muted-foreground">
          About
          <ResourceChip
            kind="data"
            glyph={blocks.about.kind === 'documents' ? 'doc' : 'connection'}
            name={blocks.about.label}
            href={blocks.about.url ?? undefined}
            title={DAY_CHIP_TITLE[blocks.about.kind]}
            neutral
            size="sm"
          />
        </span>
      )}
      {artifacts.map((title, i) => (
        <ResourceChip key={`a-${i}`} kind="app" glyph="doc" name={title} neutral size="sm" />
      ))}
      {blocks.files.map((name, i) => (
        <ResourceChip key={`f-${i}`} kind="data" glyph="doc" name={name} neutral size="sm" />
      ))}
    </div>
  )
}

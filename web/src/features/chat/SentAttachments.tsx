import { ResourceChip } from '../../patterns/ResourceChip'
import type { UserBlocks } from './userBlocks'

export const SentAttachments = ({ blocks }: { blocks: UserBlocks }) => (
  <div className="tw:flex tw:flex-wrap tw:gap-1">
    {blocks.run && <ResourceChip kind="data" glyph="flag" name={blocks.run} neutral size="sm" />}
    {blocks.artifacts.map((title, i) => (
      <ResourceChip key={`a-${i}`} kind="app" glyph="doc" name={title} neutral size="sm" />
    ))}
    {blocks.files.map((name, i) => (
      <ResourceChip key={`f-${i}`} kind="data" glyph="doc" name={name} neutral size="sm" />
    ))}
  </div>
)

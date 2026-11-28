import { ContextChip, ModeChip } from '@keboola/design'
import { describeSelection } from './contextSelection'
import type { ComposerContextState } from './useComposerContext'

export const ComposerContextChips = ({ context }: { context: ComposerContextState }) => {
  const chip = context.selection ? describeSelection(context.selection) : null
  return (
    <div className="tw:flex tw:flex-col tw:items-start tw:gap-1">
      {context.reply && (
        <ContextChip
          label={`Replying to ${context.reply.author}`}
          excerpt={context.reply.text}
          onRemove={() => context.setReply(null)}
        />
      )}
      {chip && (
        <ContextChip
          label={chip.label}
          excerpt={chip.excerpt}
          images={chip.images}
          onRemove={() => context.setSelection(null)}
        />
      )}
      {context.about?.about.kind === 'documents' && (
        <ContextChip
          label={context.about.about.title}
          excerpt={context.about.about.files.join(' · ')}
          onRemove={() => context.setAbout(null)}
        />
      )}
      {context.run && (
        <ModeChip
          removeLabel="Remove the reference to this run"
          onRemove={() => context.setRun(null)}
        >
          {`About: ${context.run.headline}`}
        </ModeChip>
      )}
    </div>
  )
}

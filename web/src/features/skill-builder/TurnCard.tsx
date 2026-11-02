import { Button, ButtonInline } from '@keboola/design'
import { CodeBlock } from '../../patterns'
import { BuilderItem } from '../../patterns/BuilderShell'
import { lineDiff } from '../../patterns/lineDiff'
import {
  OFFER_INLINE_LINES,
  diffCounts,
  diffShape,
  fieldWords,
  offerStakes,
  sizeOf,
  splitFrontmatter,
} from './conversation'
import { TYPES } from './types'
import type { Conversation } from './useConversation'
import type { SkillBuilder } from './useSkillBuilder'

export function TurnCard({
  builder,
  conversation,
}: {
  builder: SkillBuilder
  conversation: Conversation
}) {
  const { busy, undo, offer, diffOpen, peekOpen } = conversation
  if (busy || !builder.type || (!undo && !offer)) return null
  const label = TYPES[builder.type].label
  const before = undo?.names.includes('body') ? (undo.fields.body ?? '') : null
  const counts = before === null ? null : diffCounts(lineDiff(before, builder.draft.body))
  const shape = diffShape(counts)
  const proposed = offer?.fields.body
  const [frontmatter, rest] = splitFrontmatter(proposed ?? '')
  const shown = rest || frontmatter
  const long = shown.split('\n').length > OFFER_INLINE_LINES
  return (
    <div role="group" aria-label="What this turn did" aria-live="polite">
      {undo && (
        <BuilderItem
          title={`✓ Wrote ${fieldWords(undo.names)}${undo.file ? ` from ${undo.file}` : ''}.${shape ? ` ${shape}` : ''}`}
          actions={
            <span className="tw:flex tw:gap-2">
              {counts && (counts.added || counts.removed) ? (
                <ButtonInline aria-expanded={diffOpen} onClick={conversation.toggleDiff}>
                  {diffOpen ? 'Hide the changes' : 'Show what changed'}
                </ButtonInline>
              ) : null}
              <ButtonInline onClick={conversation.undoTurn}>Undo</ButtonInline>
            </span>
          }
        >
          {diffOpen && before !== null && (
            <CodeBlock code={builder.draft.body} compareTo={before} label="What changed" wrap />
          )}
        </BuilderItem>
      )}
      {offer && !offer.dismissed && (
        <BuilderItem
          title={`? ${offer.file || 'That file'} would rewrite ${fieldWords(offer.names)}.${proposed ? ` ${sizeOf(proposed)}` : ''}`}
        >
          <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
            What’s there now stays until you choose.
          </p>
          {proposed && (!long || peekOpen) && (
            <>
              <CodeBlock code={shown} label="The proposed text" wrap />
              {frontmatter && rest && (
                <p className="tw:m-0 tw:text-xs tw:text-muted-foreground">
                  …plus the file’s frontmatter block, kept as part of the document.
                </p>
              )}
            </>
          )}
          <div className="tw:flex tw:flex-wrap tw:items-center tw:gap-2">
            <Button variant="primary" size="small" onClick={conversation.takeOffer}>
              {offer.names.length > 1 ? 'Replace all' : `Replace ${fieldWords(offer.names)}`}
            </Button>
            <Button variant="secondary" size="small" onClick={conversation.keepCurrent}>
              Keep current
            </Button>
            {long && (
              <ButtonInline aria-expanded={peekOpen} onClick={conversation.togglePeek}>
                {peekOpen ? 'Hide the text' : 'Show the text'}
              </ButtonInline>
            )}
          </div>
          <p className="tw:m-0 tw:text-xs tw:text-muted-foreground">
            {offerStakes(builder.editing !== null, label)}
          </p>
        </BuilderItem>
      )}
      {offer?.dismissed && (
        <BuilderItem
          title={`— ${offer.viaUndo ? `Put ${fieldWords(offer.names)} back.` : 'Kept what was there.'} ${offer.file ? `The version from ${offer.file}` : 'That version'} is still here.`}
          actions={
            <span className="tw:flex tw:gap-2">
              <ButtonInline onClick={conversation.showOffer}>Show it again</ButtonInline>
              <ButtonInline onClick={conversation.dropOffer}>Discard it</ButtonInline>
            </span>
          }
        >
          {null}
        </BuilderItem>
      )}
    </div>
  )
}

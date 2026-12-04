import { Button } from '@keboola/design'
import { AppLink, Note, CodeBlock, pluralWord, pluralize } from '../../patterns'
import { humanError } from '../../api/errorMessages'
import type { UpdateConflict } from './api'
import { CloneButton } from './TreeMenus'
import { describeCommitError } from './uploads'
import type { CodeSession } from './useCodeSession'
import { useBrand } from '../../brand'

export type AskAgnes =
  | { kind: 'send'; onSend: (text: string) => void }
  | { kind: 'link'; href: string }

const MERGE_COMMANDS = ['git fetch origin', 'git merge origin/main', 'git push'].join('\n')

function side(text: string | null, conflict: UpdateConflict, owner: 'draft' | 'live'): string {
  if (text !== null) return text
  if (conflict.kind === 'delete_modify')
    return `Deleted in ${owner === 'draft' ? 'your draft' : 'live'}`
  return 'Not shown: binary, too large, or a secrets file'
}

function ConflictFile({ conflict, session }: { conflict: UpdateConflict; session: CodeSession }) {
  const brand = useBrand()
  const decision = session.choices[conflict.path]
  const take = decision && 'take' in decision ? decision.take : null
  const showText = conflict.kind === 'content' && conflict.mine !== null && conflict.live !== null
  return (
    <section className="tw:flex tw:min-w-0 tw:flex-col tw:gap-2" aria-label={conflict.path}>
      <h4 className="tw:m-0 tw:text-sm tw:font-medium">{conflict.path}</h4>
      {conflict.kind === 'delete_modify' ? (
        <p className="tw:m-0 tw:text-sm">One side deleted this file and the other changed it.</p>
      ) : null}
      <div className="tw:grid tw:min-w-0 tw:gap-3 tw:md:grid-cols-2">
        {showText ? (
          <>
            <CodeBlock
              label={`Your draft: ${conflict.path}`}
              code={conflict.mine ?? ''}
              compareTo={conflict.base ?? undefined}
            />
            <CodeBlock
              label={`Live: ${conflict.path}`}
              code={conflict.live ?? ''}
              compareTo={conflict.base ?? undefined}
            />
          </>
        ) : (
          <>
            <Note tone="neutral" heading="Your draft">
              {side(conflict.mine, conflict, 'draft')}
            </Note>
            <Note tone="neutral" heading="Live">
              {side(conflict.live, conflict, 'live')}
            </Note>
          </>
        )}
      </div>
      <div className="tw:flex tw:flex-wrap tw:gap-2">
        <Button
          variant={take === 'mine' ? 'primary' : 'secondary'}
          size="small"
          aria-pressed={take === 'mine'}
          disabled={session.updating || session.locked}
          disabledReason={session.locked ? `Wait until ${brand.full} finishes` : undefined}
          onClick={() => session.resolve(conflict.path, { take: 'mine' })}
        >
          Keep mine
        </Button>
        <Button
          variant={take === 'live' ? 'primary' : 'secondary'}
          size="small"
          aria-pressed={take === 'live'}
          disabled={session.updating || session.locked}
          disabledReason={session.locked ? `Wait until ${brand.full} finishes` : undefined}
          onClick={() => session.resolve(conflict.path, { take: 'live' })}
        >
          Take live
        </Button>
      </div>
    </section>
  )
}

export function ConflictPanel({ session, ask }: { session: CodeSession; ask?: AskAgnes }) {
  const brand = useBrand()
  const pending = session.pendingConflicts
  if (!pending) return null
  const { conflicts, merged } = pending
  const paths = conflicts.map((conflict) => conflict.path).join(', ')
  const message = `Merge live into draft ${session.slug} and resolve the conflicts in ${paths}; keep both changes where you can.`
  const needs = pluralWord(conflicts.length, 'needs', 'need')
  const merge = pluralWord(merged.length, 'merges', 'merge')
  return (
    <div className="tw:flex tw:min-w-0 tw:flex-col tw:gap-4">
      <Note tone="warn" heading="Updating from live">
        {pluralize(conflicts.length, 'file')} {needs} a decision. {pluralize(merged.length, 'file')}{' '}
        {merge} by themselves. Nothing changes in the draft until every file is decided.
      </Note>
      {session.updateError ? (
        <Note tone="danger" heading="Couldn't update the draft">
          {describeCommitError(session.updateError, humanError)}
        </Note>
      ) : null}
      <div className="tw:flex tw:flex-wrap tw:gap-2">
        {ask?.kind === 'send' ? (
          <Button variant="secondary" size="small" onClick={() => ask.onSend(message)}>
            Ask {brand.full} to resolve
          </Button>
        ) : ask?.kind === 'link' ? (
          <Button variant="secondary" size="small" asChild>
            <AppLink href={ask.href}>Ask {brand.full} to resolve</AppLink>
          </Button>
        ) : null}
      </div>
      {conflicts.map((conflict) => (
        <ConflictFile key={conflict.path} conflict={conflict} session={session} />
      ))}
      <div className="tw:flex tw:min-w-0 tw:flex-col tw:gap-2">
        <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
          Or merge it yourself in a clone, then push:
        </p>
        <CodeBlock label="Commands to merge live" code={MERGE_COMMANDS} />
        <div className="tw:flex tw:flex-wrap tw:gap-2">
          <CloneButton session={session} />
          <Button variant="invisible" size="small" onClick={session.cancelUpdate}>
            Cancel update
          </Button>
        </div>
      </div>
    </div>
  )
}

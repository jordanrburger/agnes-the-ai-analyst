import { Button } from '@keboola/design'
import { useState } from 'react'
import { ConfirmAction, pluralize } from '../../patterns'
import { humanError } from '../../api/errorMessages'
import type { PublishResult } from './api'
import { describeCommitError } from './uploads'
import type { CodeSession } from './useCodeSession'
import { useBrand } from '../../brand'

function blockedReason(session: CodeSession, changed: number, brand: string): string | null {
  if (session.behind) return 'Update the draft from live first'
  if (session.dirty) return 'Save or discard your unsaved edits first'
  if (session.locked) return `Wait until ${brand} finishes`
  if (changed === 0) return 'Nothing to publish: the draft is the same as live'
  return null
}

export function PublishControl({
  session,
  onPublished,
}: {
  session: CodeSession
  onPublished: (result: PublishResult) => void
}) {
  const brand = useBrand()
  const [open, setOpen] = useState(false)
  const changes = session.changes.data
  if (!session.isDraft || !session.canEdit) return null
  const changed = changes?.files.length ?? 0
  const reason = changes
    ? blockedReason(session, changed, brand.full)
    : 'Checking what changed in the draft'
  const undeployed = changes?.undeployed_main ?? []
  return (
    <>
      <Button
        variant="primary"
        size="small"
        disabled={reason !== null}
        disabledReason={reason ?? undefined}
        onClick={() => {
          session.resetPublishError()
          setOpen(true)
        }}
      >
        Publish
      </Button>
      <ConfirmAction
        open={open}
        tone="primary"
        title="Publish this draft?"
        confirmLabel="Publish"
        busyLabel="Publishing…"
        busy={session.publishing}
        error={
          session.publishError ? describeCommitError(session.publishError, humanError) : undefined
        }
        onCancel={() => setOpen(false)}
        onConfirm={() => {
          void session.publish().then(
            (result) => {
              setOpen(false)
              onPublished(result)
            },
            () => undefined,
          )
        }}
      >
        <div className="tw:flex tw:flex-col tw:gap-2 tw:text-sm">
          <p className="tw:m-0">
            {pluralize(changed, 'file')} changed. Everyone who can open {session.liveSlug} gets the
            new version, and the app restarts.
          </p>
          {undeployed.length ? (
            <>
              <p className="tw:m-0">
                {pluralize(undeployed.length, 'save')} already in the app&apos;s code but not
                deployed yet will go live too:
              </p>
              <ul className="tw:m-0 tw:pl-5">
                {undeployed.map((commit) => (
                  <li key={commit.sha}>{commit.message}</li>
                ))}
              </ul>
            </>
          ) : null}
          <p className="tw:m-0">
            Whoever publishes second updates their draft first and decides the lines you both
            changed.
          </p>
        </div>
      </ConfirmAction>
    </>
  )
}

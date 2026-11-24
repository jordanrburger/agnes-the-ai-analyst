import { Badge, Button } from '@keboola/design'
import { useMutation } from '@tanstack/react-query'
import { useState } from 'react'
import { humanError } from '../../api/errorMessages'
import type { components } from '../../api/schema'
import { CollapsibleList, ConfirmAction } from '../../patterns'
import { toast } from '../../patterns/toast'
import type { DataQuery } from './api'

export type CertifiedLock = components['schemas']['ArtifactCertifiedLock']
export type SaveVersionLock = (name: string, lock: boolean) => Promise<unknown>

function UnlockVersion({ name, save }: { name: string; save: SaveVersionLock }) {
  const [asking, setAsking] = useState(false)
  const unlock = useMutation({
    mutationFn: () => save(name, false),
    onSuccess: () => {
      setAsking(false)
      toast.success('Version unlocked')
    },
  })
  return (
    <>
      <Button
        variant="secondary"
        size="small"
        onClick={() => {
          unlock.reset()
          setAsking(true)
        }}
      >
        Unlock version
      </Button>
      <ConfirmAction
        open={asking}
        title={`Unlock the version of ${name}?`}
        body="The report follows the newest certified version again, at its next refresh. Agnes cannot lock back to an earlier version."
        confirmLabel="Unlock version"
        busyLabel="Unlocking…"
        busy={unlock.isPending}
        error={unlock.error ? humanError(unlock.error) : undefined}
        onCancel={() => setAsking(false)}
        onConfirm={() => unlock.mutate()}
      />
    </>
  )
}

export function VersionLockBadge({ query }: { query: DataQuery }) {
  if (!query.locked) return null
  return (
    <Badge variant="pill" color="gray-inverse">
      {query.behind ? 'Locked to an earlier version' : 'Version locked'}
    </Badge>
  )
}

export function VersionLock({ query, save }: { query: DataQuery; save: SaveVersionLock }) {
  const lock = useMutation({
    mutationFn: () => save(query.name, true),
    onSuccess: () => toast.success('Version locked'),
    onError: (error) => toast.error(humanError(error)),
  })
  return (
    <div className="tw:flex tw:flex-col tw:items-start tw:gap-2 tw:text-sm">
      <p className="tw:m-0 tw:text-muted-foreground">
        {query.locked
          ? query.behind
            ? `Keeps an earlier version of the certified query ${query.certified_query}. Its numbers are not marked verified.`
            : `Stays on this version of the certified query ${query.certified_query} when it is certified again.`
          : `Follows the newest certified version of ${query.certified_query}.`}
      </p>
      {query.locked ? (
        <UnlockVersion name={query.name} save={save} />
      ) : (
        <Button
          variant="secondary"
          size="small"
          disabled={lock.isPending}
          onClick={() => lock.mutate()}
        >
          {lock.isPending ? 'Locking…' : 'Lock version'}
        </Button>
      )}
    </div>
  )
}

export function UnusedVersionLocks({
  locks,
  save,
}: {
  locks: CertifiedLock[]
  save: SaveVersionLock
}) {
  const unused = locks.filter((lock) => !lock.in_use)
  if (unused.length === 0) return null
  return (
    <CollapsibleList
      label="Version locks the current version does not use"
      items={unused.map((lock) => ({
        id: `${lock.query_name}:${lock.certification_id}`,
        summary: (
          <span className="tw:flex tw:flex-wrap tw:gap-x-2">
            <span className="tw:font-semibold">{lock.query_name}</span>
            <span className="tw:text-muted-foreground">
              {lock.certified_query_slug}, not used by the current version
            </span>
          </span>
        ),
        detail: <UnlockVersion name={lock.query_name} save={save} />,
      }))}
    />
  )
}

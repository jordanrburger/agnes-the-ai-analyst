import { Badge, Button } from '@keboola/design'
import { useMutation } from '@tanstack/react-query'
import { useState } from 'react'
import { humanError } from '../../api/errorMessages'
import { useBrand } from '../../brand'
import type { components } from '../../api/schema'
import { CollapsibleList, ConfirmAction } from '../../patterns'
import { toast } from '../../patterns/toast'
import type { DataQuery } from './api'

export type CertifiedLock = components['schemas']['ArtifactCertifiedLock']
export type SaveVersionLock = (name: string, lock: boolean) => Promise<unknown>

function UnlockVersion({ name, save }: { name: string; save: SaveVersionLock }) {
  const brand = useBrand()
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
        body={`Numbers of an earlier version disappear until the newest certified version has run. They stay hidden while the query is not certified or metric governance is off. ${brand.full} cannot lock back to an earlier version.`}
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

interface LockState {
  behind?: boolean | null
  revoked?: boolean | null
}

const REVOKED = 'The locked version was revoked, numbers are hidden; unlock to follow.'

export const lockLabel = (lock: LockState) => {
  if (lock.revoked) return 'Locked to a revoked version'
  return lock.behind ? 'Locked to an earlier version' : 'Locked to this version'
}

function LockBadge({ lock }: { lock: LockState }) {
  return (
    <Badge variant="pill" color="gray-inverse">
      {lockLabel(lock)}
    </Badge>
  )
}

export function VersionLockBadge({ query }: { query: DataQuery }) {
  return query.locked ? <LockBadge lock={query} /> : null
}

const lockText = (query: DataQuery) => {
  if (!query.locked) return `Follows the newest certified version of ${query.certified_query}.`
  if (query.revoked) return REVOKED
  return query.behind
    ? `Keeps an earlier version of the certified query ${query.certified_query}. Its numbers are not marked verified.`
    : `Stays on this version of the certified query ${query.certified_query} when it is certified again.`
}

export function VersionLock({ query, save }: { query: DataQuery; save: SaveVersionLock }) {
  const lock = useMutation({
    mutationFn: () => save(query.name, true),
    onSuccess: () => toast.success('Version locked'),
    onError: (error) => toast.error(humanError(error)),
  })
  return (
    <div className="tw:flex tw:flex-col tw:items-start tw:gap-2 tw:text-sm">
      <p className="tw:m-0 tw:text-muted-foreground">{lockText(query)}</p>
      {!query.locked && (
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

export function VersionLocks({ locks, save }: { locks: CertifiedLock[]; save: SaveVersionLock }) {
  if (locks.length === 0) return null
  return (
    <div className="tw:flex tw:flex-col tw:gap-2 tw:text-sm">
      <p className="tw:m-0 tw:font-semibold">Version locks</p>
      <CollapsibleList
        search={{ text: (item) => item.words, noun: { one: 'lock', other: 'locks' } }}
        label="Version locks"
        initialCount={locks.length}
        items={locks.map((lock) => ({
          id: lock.query_name,
          words: [lock.query_name, lock.certified_query_slug],
          defaultOpen: lock.revoked,
          summary: (
            <span className="tw:flex tw:flex-wrap tw:gap-x-2">
              <span className="tw:font-semibold">{lock.query_name}</span>
              <span className="tw:text-muted-foreground">{lock.certified_query_slug}</span>
              <LockBadge lock={lock} />
              {!lock.in_use && (
                <span className="tw:text-muted-foreground">not used by the current version</span>
              )}
            </span>
          ),
          detail: (
            <div className="tw:flex tw:flex-col tw:items-start tw:gap-2">
              {lock.revoked && <p className="tw:m-0 tw:text-muted-foreground">{REVOKED}</p>}
              <UnlockVersion name={lock.query_name} save={save} />
            </div>
          ),
        }))}
      />
    </div>
  )
}

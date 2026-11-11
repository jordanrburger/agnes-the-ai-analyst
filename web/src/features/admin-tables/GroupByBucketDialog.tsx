import { Button, Checkbox } from '@keboola/design'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useMemo, useState } from 'react'
import type { ApiClient } from '../../api/client'
import { DialogShell } from '../../patterns/DialogShell'
import { ListRow } from '../../patterns/ListRow'
import { ListSearch } from '../../patterns/LongList'
import { matchesAllTerms } from '../../patterns/quickFilter'
import { StateView } from '../../patterns/StateView'
import { toast } from '../../patterns/toast'

import { packageApi } from './packageApi'
import { planBuckets, type BucketPlan } from './packageModel'
import type { RegistryRow } from './types'
import { pluralize } from '../../patterns/pluralize'

export function GroupByBucketDialog({
  open,
  onClose,
  rows,
  api,
  onDone,
}: {
  open: boolean
  onClose: () => void
  rows: readonly RegistryRow[]
  api: ApiClient
  onDone?: () => void
}) {
  const client = useMemo(() => packageApi(api), [api])
  const queryClient = useQueryClient()
  const slugs = useQuery({
    queryKey: ['admin-tables', 'package-slugs'],
    queryFn: client.slugs,
    enabled: open,
    gcTime: 0,
  })
  const plan = useMemo(() => planBuckets(rows, slugs.data ?? new Set()), [rows, slugs.data])
  const [skipped, setSkipped] = useState<ReadonlySet<string>>(new Set())
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [term, setTerm] = useState('')
  const shown = plan.filter((p) => matchesAllTerms([p.bucket, p.slug], term))
  const picks = plan.filter((p) => !p.slugExists && !skipped.has(p.bucket))

  const toggle = (bucket: string) =>
    setSkipped((prev) => {
      const next = new Set(prev)
      if (next.has(bucket)) next.delete(bucket)
      else next.add(bucket)
      return next
    })

  const createOne = async (p: BucketPlan) => {
    const pkg = await client.create(
      p.bucket,
      p.slug,
      `Auto-grouped from bucket \`${p.bucket}\` — ${pluralize(p.tableIds.length, 'table', 'tables')}.`,
    )
    const results = await Promise.allSettled(p.tableIds.map((id) => client.addTable(pkg.id, id)))
    return results.filter((r) => r.status === 'rejected').length
  }

  const submit = async () => {
    setBusy(true)
    setError('')
    const created: string[] = []
    const failed: string[] = []
    let lost = 0
    for (const p of picks) {
      try {
        lost += await createOne(p)
        created.push(p.bucket)
      } catch {
        failed.push(p.bucket)
      }
    }
    setBusy(false)
    await queryClient.invalidateQueries({ queryKey: ['admin-tables'] })
    if (failed.length) {
      setError(
        `Created ${created.length}, could not create ${failed.length}: ${failed.join(', ')}. Close this and run it again to retry the rest.`,
      )
      onDone?.()
      return
    }
    toast.success(
      `Created ${pluralize(created.length, 'package', 'packages')}${lost ? `, but ${pluralize(lost, 'table', 'tables')} could not be added — add them from the table's row menu` : ''}.`,
    )
    onDone?.()
    onClose()
  }

  let content
  if (slugs.isPending) content = <StateView state="loading" message="Loading buckets" />
  else if (slugs.isError)
    content = (
      <StateView
        state="failed"
        message="Could not load the data packages. Close this and try again."
      />
    )
  else if (plan.length === 0)
    content = <StateView state="empty" message="No buckets to group. Register some tables first." />
  else
    content = (
      <>
        {plan.length > 6 ? (
          <ListSearch
            count={plan.length}
            noun={{ one: 'bucket', other: 'buckets' }}
            value={term}
            onChange={setTerm}
          />
        ) : null}
        {shown.length === 0 ? (
          <StateView state="empty" message="No bucket matches this search." />
        ) : null}
        {shown.map((p) => (
          <ListRow
            key={p.bucket}
            interactive={false}
            title={p.bucket}
            sub={p.slug}
            muted={p.slugExists}
            note={p.slugExists ? 'A package with this slug exists — will skip' : undefined}
            noteTone="warning"
            mark={
              <Checkbox
                aria-label={`Create a package for ${p.bucket}`}
                disabled={p.slugExists || busy}
                checked={!p.slugExists && !skipped.has(p.bucket)}
                onCheckedChange={() => toggle(p.bucket)}
              />
            }
            meta={pluralize(p.tableIds.length, 'table', 'tables')}
          />
        ))}
      </>
    )

  return (
    <DialogShell
      open={open}
      size="large"
      title="Group tables by bucket"
      body="Creates one data package per bucket with that bucket's tables. The packages are not shared with anyone until you share them."
      error={error || undefined}
      onDismiss={busy ? () => undefined : onClose}
      actions={
        <>
          <Button variant="invisible" onClick={onClose} disabled={busy}>
            Cancel
          </Button>
          <Button
            onClick={() => void submit()}
            disabled={busy}
            disabledReason={
              !slugs.isSuccess
                ? 'Waiting for package names.'
                : picks.length === 0
                  ? 'Pick at least one bucket.'
                  : undefined
            }
          >
            {busy ? 'Creating…' : `Create ${pluralize(picks.length, 'package', 'packages')}`}
          </Button>
        </>
      }
    >
      {content}
    </DialogShell>
  )
}

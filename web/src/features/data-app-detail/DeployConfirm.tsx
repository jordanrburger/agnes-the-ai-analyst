import { useQuery } from '@tanstack/react-query'
import { useMemo } from 'react'
import type { ApiClient } from '../../api/client'
import { ConfirmAction } from '../../patterns'
import { dataAppCodeApi } from '../data-app-code/api'
import { firstLine, shipPlan } from './shipPlan'
import { shortSha } from './deploymentFormat'

export function DeployConfirm({
  api,
  app,
  open,
  busy,
  onCancel,
  onConfirm,
}: {
  api: ApiClient
  app: { slug: string; name: string; deployed_sha?: string | null }
  open: boolean
  busy: boolean
  onCancel: () => void
  onConfirm: (sha: string | null) => void
}) {
  const code = useMemo(() => dataAppCodeApi(api), [api])
  const changes = useQuery({
    queryKey: ['data-app-deploy-plan', app.slug, app.deployed_sha],
    queryFn: () => code.changes(app.slug, {}),
    enabled: open,
    retry: false,
    staleTime: 0,
  })
  const plan = shipPlan({
    name: app.name,
    liveSha: app.deployed_sha,
    headSha: changes.data?.head_sha,
    newCommits: changes.data?.undeployed_main ?? [],
  })
  const checking = open && changes.isPending
  return (
    <ConfirmAction
      open={open}
      title={plan.title}
      body={checking ? 'Checking what this ships…' : plan.body}
      confirmLabel={plan.confirmLabel}
      busyLabel="Deploying…"
      busy={busy}
      confirmDisabled={checking}
      confirmDisabledReason={checking ? 'Checking what this ships.' : undefined}
      tone="primary"
      onCancel={onCancel}
      onConfirm={() => onConfirm(plan.sha)}
    >
      {!checking && plan.commits.length > 0 && (
        <ul className="tw:m-0 tw:flex tw:flex-col tw:gap-1 tw:pl-5 tw:text-sm">
          {plan.commits.map((commit) => (
            <li key={commit.sha}>
              <code>{shortSha(commit.sha)}</code> {firstLine(commit.message)}
              <span className="tw:text-muted-foreground">{` · ${commit.author_name}`}</span>
            </li>
          ))}
        </ul>
      )}
    </ConfirmAction>
  )
}

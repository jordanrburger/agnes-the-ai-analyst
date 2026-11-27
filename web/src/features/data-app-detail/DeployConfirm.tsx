import { useQuery } from '@tanstack/react-query'
import { useMemo } from 'react'
import type { ApiClient } from '../../api/client'
import { ConfirmAction, StateView } from '../../patterns'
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
  app: {
    slug: string
    name: string
    deployed_sha?: string | null
    repo_mode: string
    repo_branch?: string | null
  }
  open: boolean
  busy: boolean
  onCancel: () => void
  onConfirm: (sha: string | null) => void
}) {
  const external = app.repo_mode === 'external'
  const code = useMemo(() => dataAppCodeApi(api), [api])
  const changes = useQuery({
    queryKey: ['data-app-deploy-plan', app.slug, app.deployed_sha],
    queryFn: () => code.changes(app.slug, { head: 'main' }),
    enabled: open && !external,
    retry: false,
    staleTime: 0,
  })
  const plan = shipPlan({
    name: app.name,
    liveSha: app.deployed_sha,
    headSha: external ? null : changes.data?.head_sha,
    newCommits: external ? [] : (changes.data?.undeployed_main ?? []),
    branch: external ? app.repo_branch || 'main' : null,
    unchecked: !external && changes.isError,
  })
  const checking = open && !external && changes.isPending
  return (
    <ConfirmAction
      open={open}
      title={plan.title}
      body={checking ? undefined : plan.body}
      confirmLabel={plan.confirmLabel}
      busyLabel="Deploying…"
      busy={busy}
      confirmDisabled={checking}
      confirmDisabledReason={checking ? 'Checking what this ships.' : undefined}
      tone="primary"
      onCancel={onCancel}
      onConfirm={() => onConfirm(plan.sha)}
    >
      <div data-ship-plan={checking ? 'checking' : plan.kind}>
        {checking && <StateView state="loading" message="Checking what this ships…" />}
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
      </div>
    </ConfirmAction>
  )
}

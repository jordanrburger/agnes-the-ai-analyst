import { ApiError } from '../../api/errors'
import type { DataAppDeployment } from './types'

type StartClient = {
  deployments: (slug: string) => Promise<{ deployments: DataAppDeployment[] }>
  start: (slug: string, sha: string) => Promise<unknown>
}

export const NO_WORKING_VERSION =
  'No version of this app has run yet. Deploy the latest code instead.'

export function lastWorkingSha(
  deployments: readonly DataAppDeployment[],
  deployedSha: string | null | undefined,
): string | null {
  if (deployments.length === 0) return deployedSha || null
  const worked = deployments
    .filter((d) => d.state === 'succeeded' && d.mode !== 'dev' && Boolean(d.sha))
    .sort((a, b) =>
      (b.finished_at ?? b.started_at ?? '').localeCompare(a.finished_at ?? a.started_at ?? ''),
    )
  return worked[0]?.sha ?? null
}

async function historyOrEmpty(
  client: StartClient,
  slug: string,
): Promise<readonly DataAppDeployment[]> {
  try {
    return (await client.deployments(slug)).deployments
  } catch (failure) {
    if (
      failure instanceof ApiError &&
      (failure.status === 501 || failure.code === 'requires_postgres_backend')
    )
      return []
    throw failure
  }
}

export async function startLastWorking(
  client: StartClient,
  slug: string,
  deployedSha: string | null | undefined,
): Promise<unknown> {
  const sha = lastWorkingSha(await historyOrEmpty(client, slug), deployedSha)
  if (!sha) throw new Error(NO_WORKING_VERSION)
  return client.start(slug, sha)
}

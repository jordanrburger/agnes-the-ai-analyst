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

export async function startLastWorking(
  client: StartClient,
  slug: string,
  deployedSha: string | null | undefined,
): Promise<unknown> {
  const { deployments } = await client.deployments(slug)
  const sha = lastWorkingSha(deployments, deployedSha)
  if (!sha) throw new Error(NO_WORKING_VERSION)
  return client.start(slug, sha)
}

import { pluralize } from '../../patterns/pluralize'
import { shortSha } from './deploymentFormat'

export interface ShipCommit {
  sha: string
  message: string
  author_name: string
}

export interface ShipPlan {
  title: string
  body: string
  confirmLabel: string
  sha: string | null
  commits: ShipCommit[]
}

const RESTART = 'The app restarts, which takes about 20 seconds, and anyone using it has to reload.'

export function shipPlan(input: {
  name: string
  liveSha: string | null | undefined
  headSha: string | null | undefined
  newCommits: ShipCommit[]
  branch?: string | null
  unchecked?: boolean
}): ShipPlan {
  const { name, liveSha, headSha, newCommits, branch, unchecked } = input
  if (unchecked)
    return {
      title: `Deploy the latest code to ${name}?`,
      body: `Couldn't check what this ships. Deploying anyway ships whatever is newest on main and replaces the version that's live. ${RESTART}`,
      confirmLabel: 'Deploy anyway',
      sha: null,
      commits: [],
    }
  if (!headSha)
    return {
      title: `Deploy the latest code to ${name}?`,
      body: branch
        ? `It deploys whatever is on the ${branch} branch now and replaces the version that's live. ${RESTART}`
        : `It replaces the version that's live now. ${RESTART}`,
      confirmLabel: 'Deploy',
      sha: null,
      commits: [],
    }
  if (headSha === liveSha)
    return {
      title: `Redeploy ${name}?`,
      body: `It ships ${shortSha(headSha)} again, the version that's live now. ${RESTART}`,
      confirmLabel: 'Redeploy',
      sha: headSha,
      commits: [],
    }
  const since = newCommits.length
    ? `${pluralize(newCommits.length, 'new commit')} since the live version ${shortSha(liveSha)}`
    : `in place of the live version ${shortSha(liveSha)}`
  return {
    title: `Deploy the latest code to ${name}?`,
    body: `It ships ${shortSha(headSha)}, ${since}. ${RESTART}`,
    confirmLabel: `Deploy ${shortSha(headSha)}`,
    sha: headSha,
    commits: newCommits.slice(0, 3),
  }
}

export function firstLine(message: string): string {
  return message.split('\n')[0]?.trim() || '(no message)'
}

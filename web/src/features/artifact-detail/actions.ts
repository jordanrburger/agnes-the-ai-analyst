import type { ArtifactDetail, PageContext } from './api'
import { atLeast, isTrashed } from './model'

export type ConfirmKind =
  | 'restore'
  | 'rotate'
  | 'clear-password'
  | 'trash'
  | 'purge'
  | { kind: 'make-current'; number: number }
  | { kind: 'delete-version'; number: number }

export interface ConfirmCopy {
  title: string
  body: string
  confirmLabel: string
  tone: 'danger' | 'primary'
  done: string
}

export const confirmCopy = (confirm: ConfirmKind): ConfirmCopy => {
  if (typeof confirm === 'object')
    return confirm.kind === 'make-current'
      ? {
          title: `Make v${confirm.number} the current version?`,
          body: 'Readers see this version until you change it again.',
          confirmLabel: 'Make current',
          tone: 'primary',
          done: `v${confirm.number} is now the current version`,
        }
      : {
          title: `Delete v${confirm.number}?`,
          body: 'This cannot be undone.',
          confirmLabel: 'Delete',
          tone: 'danger',
          done: `Deleted v${confirm.number}`,
        }
  const simple: Record<Exclude<ConfirmKind, object>, ConfirmCopy> = {
    restore: {
      title: 'Restore this Artifact?',
      body: 'It becomes reachable at its link again.',
      confirmLabel: 'Restore',
      tone: 'primary',
      done: 'Restored',
    },
    rotate: {
      title: 'Rotate the link?',
      body: 'The old link stops working immediately — anyone who needs the new one has to be told.',
      confirmLabel: 'Rotate',
      tone: 'danger',
      done: 'Link rotated',
    },
    'clear-password': {
      title: 'Clear the password?',
      body: 'The link becomes readable without one.',
      confirmLabel: 'Clear password',
      tone: 'danger',
      done: 'Password cleared',
    },
    trash: {
      title: 'Move to trash?',
      body: 'It stops being reachable at its link until restored.',
      confirmLabel: 'Move to trash',
      tone: 'danger',
      done: 'Moved to trash',
    },
    purge: {
      title: 'Purge permanently?',
      body: 'Every version, blob and comment is deleted. This cannot be undone.',
      confirmLabel: 'Purge',
      tone: 'danger',
      done: 'Purged',
    },
  }
  return simple[confirm]
}

export interface Abilities {
  manage: boolean
  owner: boolean
  trashed: boolean
  hasLink: boolean
  rename: boolean
  rotate: boolean
  setPassword: boolean
  clearPassword: boolean
  trash: boolean
  purge: boolean
  restore: boolean
  share: boolean
}

export const abilities = (artifact: ArtifactDetail, context: PageContext): Abilities => {
  const manage = atLeast(context.level, 'manage')
  const owner = atLeast(context.level, 'owner')
  const trashed = isTrashed(artifact)
  const hasLink = Boolean(artifact.url)
  return {
    manage,
    owner,
    trashed,
    hasLink,
    rename: manage && !trashed,
    rotate: owner && hasLink,
    setPassword: owner && hasLink && artifact.visibility === 'public',
    clearPassword: owner && hasLink && Boolean(artifact.has_password),
    trash: manage && !trashed,
    purge: owner && trashed,
    restore: manage && trashed,
    share: owner && !trashed,
  }
}

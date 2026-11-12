import { TIER_LABEL } from '../../patterns/sharing'
import type { MemoryDomain } from './types'
import { pluralize } from '../../patterns/pluralize'

export const KEEP_LOCAL = 'Keep a local copy'

export const itemsCount = (n: number): string => pluralize(n, 'item')

export const askPrompt = (domain: MemoryDomain): string =>
  `Tell me what you know about ${domain.name ?? domain.slug} from our corporate memory.`

export const availability = (
  domain: MemoryDomain,
): { label: string; tone: 'ready' | 'draft'; note: string } => {
  if (domain.requirement === 'required')
    return {
      label: `${TIER_LABEL.required} — always downloaded`,
      tone: 'ready',
      note: 'Set to Automatic for your groups, so it always travels with your workspace.',
    }
  if (domain.in_stack)
    return {
      label: 'Downloaded locally',
      tone: 'ready',
      note: '`agnes pull` keeps this domain on your laptop.',
    }
  return {
    label: 'Not downloaded',
    tone: 'draft',
    note: 'You already have access to this domain. Keep a local copy so `agnes pull` downloads it too.',
  }
}

export const LIBRARY_BACK = { href: '/library', label: 'Back to library' }

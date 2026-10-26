import type {
  CapabilityItem,
  CapabilityKind,
  CapabilityStatus,
  ProseDocBlock,
} from '../../patterns/ProseBlocks'
import type { FeatureAvailability, FeaturePage, FeaturePageBlock } from './types'

type Editorial = 'available' | 'admin_turns_on' | 'experimental'
type Maturity = 'stable' | 'experimental'

const EXPERIMENTAL: CapabilityKind = { label: 'Experimental', color: 'amber-inverse' }

const AVAILABILITY_CHIP: Record<FeatureAvailability, CapabilityStatus> = {
  on: { label: 'On here', tone: 'ready' },
  off_admin: { label: 'Off — your admin can turn it on', tone: 'paused' },
  off_operator: { label: 'Off — set up by your operator', tone: 'paused' },
  not_on_this_instance: { label: 'Not available here', tone: 'unavailable' },
}

const EDITORIAL_CHIP: Record<Editorial, CapabilityStatus> = {
  available: { label: 'Available', tone: 'ready' },
  admin_turns_on: { kind: { label: 'Admin turns on', color: 'gray-inverse' } },
  experimental: { kind: EXPERIMENTAL },
}

export function capabilityChip(
  status: Editorial | null | undefined,
  maturity: Maturity | null | undefined,
  availability: FeatureAvailability | null | undefined,
): CapabilityStatus | undefined {
  const experimental = maturity === 'experimental' || status === 'experimental'
  if (availability) {
    const chip = AVAILABILITY_CHIP[availability]
    return experimental ? { ...chip, kind: EXPERIMENTAL } : chip
  }
  return status ? EDITORIAL_CHIP[status] : undefined
}

export function plainText(markdown: string): string {
  return markdown
    .replace(/\[([^\]]+)\]\([^)]*\)/g, '$1')
    .replace(/[*_`]/g, '')
    .replace(/\s+/g, ' ')
    .trim()
}

const HEADING_ID = /^(#{1,6}\s.*?)\s*\{#[\w-]+\}\s*$/
const FENCE = /^\s*(```|~~~)/

export function stripHeadingIds(markdown: string): string {
  let fenced = false
  return markdown
    .split('\n')
    .map((line) => {
      if (FENCE.test(line)) fenced = !fenced
      return fenced ? line : line.replace(HEADING_ID, '$1')
    })
    .join('\n')
}

export function blockOf(block: FeaturePageBlock): ProseDocBlock {
  switch (block.type) {
    case 'prose':
      return { kind: 'prose', source: stripHeadingIds(block.markdown) }
    case 'capabilities':
      return {
        kind: 'capabilities',
        items: block.cards.map((card): CapabilityItem => ({
          title: card.title,
          text: plainText(card.text),
          requires: card.requires ? plainText(card.requires) : undefined,
          status: capabilityChip(card.status, card.maturity, card.availability),
        })),
      }
    case 'diagram':
      return {
        kind: 'diagram',
        source: block.mermaid,
        title: block.title || undefined,
        caption: block.caption || undefined,
      }
    case 'screenshot':
      return {
        kind: 'screenshot',
        src: block.src,
        alt: block.alt,
        width: block.width,
        height: block.height,
        caption: block.caption || undefined,
      }
    case 'divider':
      return { kind: 'divider', label: block.label }
  }
}

export function pageBlocks(page: FeaturePage): ProseDocBlock[] {
  return [
    ...page.intro.map(blockOf),
    ...page.sections.flatMap((section): ProseDocBlock[] => [
      { kind: 'prose', source: `## ${section.title}`, id: section.id },
      ...section.blocks.map(blockOf),
    ]),
  ]
}

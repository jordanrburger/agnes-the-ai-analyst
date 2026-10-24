import type { AuraState } from '../aura/auraColors'
import { GLASS_SHAPES, type GlassColour, type GlassShape } from '../glass/glassLooks'
import type { GelState } from './engine'

export const GEL_COLOR: Record<GlassColour, [string, string]> = {
  cobalt: ['#5c9bfa', '#1a3fe6'],
  violet: ['#b97ef2', '#7032d9'],
  magenta: ['#f67ad5', '#d02eb4'],
  rose: ['#fb6577', '#e61a53'],
  amber: ['#ffbb3d', '#f4541c'],
  lime: ['#b6e85a', '#4fb81f'],
  emerald: ['#3ed98a', '#0f9c6b'],
  teal: ['#36d6e6', '#1088b8'],
  pearl: ['#eaeaf0', '#acacbd'],
  midnight: ['#7c86f6', '#3a30c4'],
}

export const gelShapeIndex = (shape: GlassShape): number => GLASS_SHAPES.indexOf(shape)

export function gelStateFor(
  state: AuraState,
  { draft = false }: { draft?: boolean } = {},
): GelState {
  if (state === 'offline') return 'paused'
  if (draft && state === 'idle') return 'draft'
  return state
}

export const gelCalm = (size: number, lively: boolean) => size < 48 && !lively

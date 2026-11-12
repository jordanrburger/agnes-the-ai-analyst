import { avatarColors } from './avatarSvg'

export function auraPhase(seed: string) {
  let h = 0
  for (let i = 0; i < seed.length; i++) h = (h * 31 + seed.charCodeAt(i)) >>> 0
  return (h % 1000) / 1000
}

export type AuraState =
  | 'idle'
  | 'thinking'
  | 'working'
  | 'responding'
  | 'success'
  | 'attention'
  | 'error'
  | 'offline'

export const AURA_STATES: readonly AuraState[] = [
  'idle',
  'thinking',
  'working',
  'responding',
  'success',
  'attention',
  'error',
  'offline',
]

export const auraTint = (seed: string, agnes = false) => avatarColors(seed, agnes).main

export function auraVars(seed: string, size: number, agnes = false): Record<string, string> {
  const c = avatarColors(seed, agnes)
  const phase = auraPhase(seed)
  return {
    '--s': String(size),
    '--a-main': c.main,
    '--a-light': c.light,
    '--a-blink': `${5 + phase * 4}s`,
    '--a-delay': `${-phase * 9}s`,
  }
}

export const auraClass = (
  state: AuraState,
  size: number,
  opts: { agnes?: boolean; awake?: boolean } = {},
) =>
  `aura is-${state}${size < 32 ? ' is-tiny' : ''}${opts.agnes ? ' aura--agnes' : ''}${opts.awake ? ' aura--awake' : ''}`

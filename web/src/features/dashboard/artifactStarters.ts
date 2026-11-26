import type { HomePin } from './api'
import { tileLabel } from './tileView'

export interface ArtifactStarter {
  id: string
  label: string
  reason: string
  prompt: string
}

export const STARTERS_SHOWN = 3
const FROM_NUMBERS = 2

const GENERIC: ArtifactStarter[] = [
  {
    id: 'key-numbers',
    label: 'One page of our key numbers',
    reason: 'Revenue, customers and usage, each with its trend',
    prompt:
      'Make an artifact with one page of our key numbers: revenue, customers and product usage, each with its trend over the last three months.',
  },
  {
    id: 'what-changed',
    label: 'What changed this month',
    reason: 'The biggest moves in our data, with likely reasons',
    prompt:
      'Make an artifact that shows what changed most in our data this month compared with last month, and explains the likely reasons.',
  },
  {
    id: 'weekly-update',
    label: 'A weekly business update',
    reason: 'A short summary you can share with the team',
    prompt:
      'Make an artifact with a short weekly business update: the main numbers, what moved since last week, and anything that needs a decision.',
  },
]

export function artifactStarters(pins: HomePin[]): ArtifactStarter[] {
  const names = [
    ...new Set(
      pins
        .filter((pin) => pin.available)
        .map((pin) => tileLabel(pin.query_name, pin.query_description)),
    ),
  ].slice(0, FROM_NUMBERS)
  const fromNumbers = names.map((name) => ({
    id: `number:${name}`,
    label: `Weekly update on ${name}`,
    reason: 'Latest value, what changed and why',
    prompt: `Make an artifact with a weekly update on ${name}: the latest value, how it changed since last week, and what drove the change.`,
  }))
  return [...fromNumbers, ...GENERIC].slice(0, STARTERS_SHOWN)
}

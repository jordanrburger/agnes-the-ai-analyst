import type { components } from '../../api/schema'
import { formatNumber } from '../../patterns/numberFormat'
import { STATUS_WORDS, type StatusTone } from '../../patterns/statusWords'

export type Computer = components['schemas']['ComputerOut']
export type ComputerService = components['schemas']['ServiceOut']
export type ComputerFile = components['schemas']['FileEntryOut']
export type ComputerCapacity = components['schemas']['Capacity']

export const HOME_PATH = '/home/agent'

export const COMPUTER_WORDS = { asleep: 'Asleep', starting: 'Starting' } as const

export interface ComputerStatus {
  tone: StatusTone
  label: string
}

export function computerStatus(
  row: Pick<Computer, 'status'> & { ready?: boolean | null },
  probed = false,
): ComputerStatus {
  switch (row.status) {
    case 'running':
      if (row.ready === null) return { tone: 'unavailable', label: STATUS_WORDS.unavailable }
      return probed && !row.ready
        ? { tone: 'running', label: COMPUTER_WORDS.starting }
        : { tone: 'ready', label: STATUS_WORDS.running }
    case 'starting':
      return { tone: 'running', label: COMPUTER_WORDS.starting }
    case 'hibernated':
    case 'stopped':
      return { tone: 'stopped', label: COMPUTER_WORDS.asleep }
    case 'error':
      return { tone: 'failed', label: STATUS_WORDS.failed }
    default:
      return { tone: 'unavailable', label: STATUS_WORDS.unavailable }
  }
}

export const isAsleep = (row: Pick<Computer, 'status'>): boolean =>
  row.status === 'hibernated' || row.status === 'stopped'

export function capacityLine(capacity: ComputerCapacity): string {
  if (capacity.max <= 0) return `${formatNumber(capacity.running)} running`
  const used = `${formatNumber(capacity.running)} of ${formatNumber(capacity.max)} running on this host`
  return capacity.running >= capacity.max ? `${used} · new starts wait for an idle one` : used
}

export const OWNER_DISPLAY = ':99'

export function screenSrc(row: Pick<Computer, 'id' | 'view_path'>, interactive: boolean): string {
  const url = new URL(row.view_path, 'http://placeholder.invalid')
  url.searchParams.set('embedded', '1')
  url.searchParams.set('view_only', interactive ? '0' : '1')
  if (!url.searchParams.has('path'))
    url.searchParams.set('path', `computers/${row.id}/view/websockify`)
  return `${url.pathname}${url.search}`
}

export const ROOTS = [
  { label: 'Home', path: HOME_PATH },
  { label: 'Work', path: '/work' },
] as const

export function rootOf(path: string): (typeof ROOTS)[number] {
  return ROOTS.find((root) => path === root.path || path.startsWith(`${root.path}/`)) ?? ROOTS[0]
}

export function parentPath(path: string): string | null {
  const trimmed = path.replace(/\/+$/, '')
  if (ROOTS.some((root) => root.path === trimmed)) return null
  const cut = trimmed.lastIndexOf('/')
  return cut <= 0 ? null : trimmed.slice(0, cut)
}

export function joinPath(dir: string, name: string): string {
  return `${dir.replace(/\/+$/, '')}/${name}`
}

export interface Crumb {
  label: string
  path: string
}

export function crumbs(path: string): Crumb[] {
  const root = rootOf(path)
  const rest = path.slice(root.path.length).split('/').filter(Boolean)
  return [
    { label: root.label, path: root.path },
    ...rest.map((part, index) => ({
      label: part,
      path: `${root.path}/${rest.slice(0, index + 1).join('/')}`,
    })),
  ]
}

export const byDefaultThenName = (a: Computer, b: Computer): number =>
  Number(b.is_default) - Number(a.is_default) || a.name.localeCompare(b.name)

export function computerOfAgent(
  computers: readonly Computer[] | undefined,
  agentId: string,
): Computer | undefined {
  if (!computers) return undefined
  return (
    computers.find((computer) => (computer.agents ?? []).some((agent) => agent.id === agentId)) ??
    computers.find((computer) => computer.is_default)
  )
}

export interface HandControl {
  shown: boolean
  hold: boolean
  disabledReason?: string
}

export function handControl(computer: Computer): HandControl {
  const hold = Boolean(computer.held)
  if (!computer.browser) return { shown: false, hold }
  if (hold) return { shown: true, hold }
  if (isAsleep(computer))
    return {
      shown: true,
      hold,
      disabledReason: 'The computer is asleep. Start it to take control.',
    }
  if (computer.status === 'starting')
    return { shown: true, hold, disabledReason: 'The computer is still starting.' }
  if (computer.status !== 'running')
    return { shown: true, hold, disabledReason: 'The computer is not running.' }
  return { shown: true, hold }
}

export const hasNoBrowser = (computer: Pick<Computer, 'browser_ready'>): boolean =>
  computer.browser_ready === false

export const NO_BROWSER_HEADING = 'This computer has no browser'
export const browserUnknownHeading = (brand: string) =>
  `${brand} could not check this computer’s browser`
export const BROWSER_UNKNOWN_NOTE = 'If an agent reports no browser tools, restart the computer.'

export const hasUnknownBrowser = (
  computer: Pick<Computer, 'browser' | 'status' | 'ready' | 'browser_ready'>,
): boolean =>
  computer.browser &&
  computer.status === 'running' &&
  Boolean(computer.ready) &&
  computer.browser_ready == null

export const noBrowserNote = (brand: string) =>
  `Its image is out of date, so agents on it have no browser tools. ${brand} builds a new image on the host; restart the computer once it is ready (Reset keeps your files and logins).`

export function computerOrigin(origin: string): string {
  return origin.replace(/^https?:\/\//, '')
}

export const SCREEN_ASLEEP_LINE = 'Nothing on screen until an agent starts it'
export const SCREEN_HELD_LINE =
  'You have control. Your keyboard and mouse go to the computer. Hand back when you are done; the run continues from there.'
export const SCREEN_DRIVING_LINE =
  'The agent is driving. Take control any time; the run waits while you have it.'
export const SCREEN_HELD_SHORT = 'Your keyboard and mouse go to the computer'
export const SCREEN_DRIVING_SHORT = 'An agent is driving · Take control any time'
export const OWN_ASLEEP_LINE = 'Starts on first use. Its logins, files and services are its own.'

export function heldScreenLine(name: string | null | undefined): string {
  return `You have control of ${name ? `${name}’s` : 'the agent’s'} screen. Your keyboard and mouse go to it. Hand back when you are done; the run continues from there.`
}

export function screenLine(computer: Computer, short = false): string {
  if (isAsleep(computer) || computer.status === 'error') return SCREEN_ASLEEP_LINE
  if (computer.held && computer.held_screen) return heldScreenLine(computer.held_screen.agent_name)
  if (computer.held) return short ? SCREEN_HELD_SHORT : SCREEN_HELD_LINE
  return short ? SCREEN_DRIVING_SHORT : SCREEN_DRIVING_LINE
}

export const KIND_WORDS: Record<string, string> = {
  vm: 'Full machine',
  container: 'Lightweight',
}

export const LEAD_DEFAULT =
  'A persistent machine of your own, run by this instance: a shell, files, a browser that keeps its logins, Docker inside. Every agent works in it unless you give one a computer of its own.'
export const LEAD_OTHER =
  'A second computer, made for one agent. Its logins, files and services stay apart from your default computer. It starts on first use.'

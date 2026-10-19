export interface IdentityColor {
  name: IdentityName
  ink: string
  main: string
  line: string
  soft: string
  inkDark: string
  mainDark: string
  avatar: readonly [deep: string, mid: string, light: string]
}

export type IdentityName =
  'mint' | 'aqua' | 'sky' | 'cobalt' | 'navy' | 'orchid' | 'violet' | 'amber'

export const IDENTITY_COLORS: readonly IdentityColor[] = [
  {
    name: 'mint',
    ink: '#098464',
    main: '#1fd3a3',
    line: '#bae7d4',
    soft: '#e8fbf3',
    inkDark: '#ace7cf',
    mainDark: '#1fd3a3',
    avatar: ['#009873', '#1fd3a3', '#86f9d0'],
  },
  {
    name: 'aqua',
    ink: '#06808e',
    main: '#13bccf',
    line: '#bbe3ea',
    soft: '#e8fafc',
    inkDark: '#ade2ea',
    mainDark: '#13bccf',
    avatar: ['#008391', '#13bccf', '#7ce3f2'],
  },
  {
    name: 'sky',
    ink: '#007ac1',
    main: '#1b9cf0',
    line: '#bce0fe',
    soft: '#eef7ff',
    inkDark: '#b6ddfe',
    mainDark: '#1b9cf0',
    avatar: ['#0068a5', '#1b9cf0', '#80c5fe'],
  },
  {
    name: 'cobalt',
    ink: '#3e6fd1',
    main: '#2f74ff',
    line: '#c8dcff',
    soft: '#f1f6ff',
    inkDark: '#c3d8fe',
    mainDark: '#2f74ff',
    avatar: ['#003ebd', '#2f74ff', '#77a6fd'],
  },
  {
    name: 'navy',
    ink: '#2b4292',
    main: '#3a55b1',
    line: '#c6d4f6',
    soft: '#eff3ff',
    inkDark: '#bdcdf6',
    mainDark: '#3a55b1',
    avatar: ['#1c2f79', '#3a55b1', '#5975c7'],
  },
  {
    name: 'orchid',
    ink: '#8f55bb',
    main: '#b25df0',
    line: '#e8cfff',
    soft: '#f9f3ff',
    inkDark: '#e5cbfe',
    mainDark: '#b25df0',
    avatar: ['#7e1fb6', '#b25df0', '#d09afe'],
  },
  {
    name: 'violet',
    ink: '#7260cc',
    main: '#7247f0',
    line: '#d8d6ff',
    soft: '#f5f5ff',
    inkDark: '#d4d2fe',
    mainDark: '#7247f0',
    avatar: ['#4603ab', '#7247f0', '#9482fe'],
  },
  {
    name: 'amber',
    ink: '#b66005',
    main: '#f59e0b',
    line: '#fbdaa2',
    soft: '#fef5e7',
    inkDark: '#ffe3a1',
    mainDark: '#f59e0b',
    avatar: ['#bf6403', '#f59e0b', '#ffd257'],
  },
]

export const RESOURCE_IDENTITY: Record<string, IdentityName> = {
  data: 'aqua',
  table: 'aqua',
  skill: 'violet',
  plugin: 'cobalt',
  connection: 'cobalt',
  app: 'mint',
  file: 'amber',
  library: 'amber',
  collection: 'amber',
  agent: 'navy',
  memory: 'orchid',
  recipe: 'sky',
}

export const identityByName = (name: string) => IDENTITY_COLORS.find((c) => c.name === name)

const AGENT_COLOR_NAMES: readonly IdentityName[] = [
  'mint',
  'aqua',
  'sky',
  'cobalt',
  'navy',
  'violet',
  'orchid',
  'amber',
]
export const AGENT_COLORS: readonly IdentityColor[] = AGENT_COLOR_NAMES.map((n) =>
  identityByName(n)!,
)

export function seedHash(seed: string): number {
  let h = 2166136261
  for (let i = 0; i < seed.length; i++) {
    h ^= seed.charCodeAt(i)
    h = Math.imul(h, 16777619)
  }
  h ^= h >>> 13
  h = Math.imul(h, 0x5bd1e995)
  h ^= h >>> 15
  return h >>> 0
}

export function identityFor(
  seed: string,
  from: readonly IdentityColor[] = IDENTITY_COLORS,
): IdentityColor {
  return from[seedHash(seed) % from.length]!
}

export const agentColorFor = (seed: string) => identityFor(seed, AGENT_COLORS)

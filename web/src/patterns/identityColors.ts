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
  | 'mint'
  | 'aqua'
  | 'sky'
  | 'cobalt'
  | 'navy'
  | 'orchid'
  | 'violet'
  | 'amber'
  | 'lime'
  | 'green'
  | 'teal'
  | 'pink'
  | 'peach'
  | 'slate'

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
  {
    name: 'lime',
    ink: '#66740a',
    main: '#b5cb33',
    line: '#d7e1b4',
    soft: '#f5f9e9',
    inkDark: '#d3dfa7',
    mainDark: '#b5cb33',
    avatar: ['#8ea116', '#b5cb33', '#ddf08c'],
  },
  {
    name: 'green',
    ink: '#01804f',
    main: '#2eba7a',
    line: '#bae7cc',
    soft: '#ebfcf1',
    inkDark: '#aee7c5',
    mainDark: '#2eba7a',
    avatar: ['#128e5a', '#2eba7a', '#85deac'],
  },
  {
    name: 'teal',
    ink: '#0f7c77',
    main: '#08b6af',
    line: '#ade8e3',
    soft: '#e7fcfa',
    inkDark: '#9ce8e2',
    mainDark: '#08b6af',
    avatar: ['#048a84', '#08b6af', '#7ddbd4'],
  },
  {
    name: 'pink',
    ink: '#a14876',
    main: '#e356a2',
    line: '#fbcbe0',
    soft: '#fff3f8',
    inkDark: '#ffc4de',
    mainDark: '#e356a2',
    avatar: ['#b5297b', '#e356a2', '#fe92c7'],
  },
  {
    name: 'peach',
    ink: '#9d5728',
    main: '#f3a677',
    line: '#f7d2bd',
    soft: '#fff4ee',
    inkDark: '#fbccb1',
    mainDark: '#f3a677',
    avatar: ['#c77e50', '#f3a677', '#feddc9'],
  },
  {
    name: 'slate',
    ink: '#52657d',
    main: '#8094ae',
    line: '#d2dce8',
    soft: '#f3f7fc',
    inkDark: '#cdd9e8',
    mainDark: '#8094ae',
    avatar: ['#566b86', '#8094ae', '#b9c9de'],
  },
]

export const RESOURCE_IDENTITY: Record<string, IdentityName> = {
  data: 'aqua',
  table: 'aqua',
  skill: 'violet',
  plugin: 'cobalt',
  connection: 'cobalt',
  app: 'mint',
  page: 'sky',
  file: 'amber',
  library: 'amber',
  collection: 'amber',
  agent: 'navy',
  memory: 'orchid',
  recipe: 'sky',
}

export const identityByName = (name: string) => IDENTITY_COLORS.find((c) => c.name === name)

const AGENT_COLOR_NAMES: readonly IdentityName[] = [
  'lime',
  'green',
  'teal',
  'sky',
  'slate',
  'violet',
  'orchid',
  'pink',
  'peach',
  'amber',
]

const BUILTIN_AGENT_COLORS: Record<string, IdentityName> = {
  'builtin:account-brief': 'amber',
  'builtin:anomaly-watcher': 'teal',
  'builtin:board-metrics-pack': 'violet',
  'builtin:churn-early-warning': 'peach',
  'builtin:cohort-retention': 'green',
  'builtin:data-freshness-monitor': 'slate',
  'builtin:metric-explainer': 'pink',
  'builtin:month-end-close-check': 'lime',
  'builtin:pipeline-hygiene-review': 'sky',
  'builtin:sql-helper': 'orchid',
  'builtin:support-ticket-triage': 'amber',
  'builtin:weekly-kpi-digest': 'teal',
}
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

const FROM_EIGHT: readonly IdentityName[] = [
  'green',
  'teal',
  'sky',
  'slate',
  'pink',
  'violet',
  'orchid',
  'amber',
]
const EXTRA: readonly IdentityName[] = ['lime', 'peach']

function hashedAgentColor(seed: string): IdentityName {
  const h = seedHash(seed)
  if ((h >>> 3) % 5 === 0) return EXTRA[(h >>> 6) % 2]!
  return FROM_EIGHT[h % 8]!
}

export function agentColorFor(seed: string): IdentityColor {
  const assigned = Object.hasOwn(BUILTIN_AGENT_COLORS, seed)
    ? BUILTIN_AGENT_COLORS[seed]
    : undefined
  return identityByName(assigned ?? hashedAgentColor(seed))!
}

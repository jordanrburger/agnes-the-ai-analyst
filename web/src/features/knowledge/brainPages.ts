import type { Bootstrap } from '../../bootstrap'
import { brandNames } from '../../brand'
import { brainScoreAvailable } from '../brain-score/api'
import { decisionsAvailable } from './tabs'

export type BrainBootstrap = Pick<Bootstrap, 'switches' | 'user' | 'nav' | 'flags' | 'instance'>

export type BrainPartId = 'conversations' | 'learning' | 'brain' | 'answers'

export interface BrainPart {
  id: BrainPartId
  title: string
  adminTitle: string
  step: string
  adminStep: string
}

export const BRAIN_PARTS: readonly BrainPart[] = [
  {
    id: 'conversations',
    title: 'Your conversations',
    adminTitle: 'Conversations',
    step: '{brand} listens',
    adminStep: 'Everyone, every surface',
  },
  {
    id: 'learning',
    title: 'Learning',
    adminTitle: 'Learning',
    step: '{brand} notices what you teach it',
    adminStep: 'All domains',
  },
  {
    id: 'brain',
    title: 'Your Brain',
    adminTitle: 'The Brain',
    step: 'What {brand} knows',
    adminStep: 'Everything stored',
  },
  {
    id: 'answers',
    title: 'Your answers',
    adminTitle: 'Answers',
    step: '{brand} uses it',
    adminStep: 'How well it works',
  },
]

export type BrainMenuGroup = 'main' | 'stores' | 'domains'

export interface BrainSubPage {
  label: string
  href: string
  available?: (bootstrap: BrainBootstrap) => boolean
}

export interface BrainPage {
  id: string
  label: string
  href: string
  description: string
  part?: BrainPartId
  home?: 'user' | 'admin'
  menu?: BrainMenuGroup
  adminOnly?: boolean
  available: (bootstrap: BrainBootstrap) => boolean
  routes: readonly string[]
  subPages?: readonly BrainSubPage[]
  hidden?: string
}

const knowledgeOn = (b: BrainBootstrap) => b.switches?.knowledge === true
const guard = (b: BrainBootstrap, name: string) => b.flags?.guards[name] === true
const isAdmin = (b: BrainBootstrap) => b.user.is_admin === true
const myMemoryOpens = (b: BrainBootstrap) =>
  b.flags?.guards.user_memory !== false && b.flags?.access.user_memory !== false
const readsTranscripts = (b: BrainBootstrap) =>
  isAdmin(b) && b.flags?.requires?.transcript_access !== false

export const BRAIN_PAGES: readonly BrainPage[] = [
  {
    id: 'home',
    label: 'Your Brain',
    href: '/knowledge',
    description: 'Everything {brand} uses when it answers you, part by part.',
    home: 'user',
    menu: 'main',
    available: knowledgeOn,
    routes: ['/knowledge'],
  },
  {
    id: 'map',
    label: 'Map',
    href: '/knowledge/map',
    description: 'The things your company works with and how they connect.',
    part: 'brain',
    menu: 'main',
    available: knowledgeOn,
    routes: ['/knowledge/map'],
  },
  {
    id: 'review',
    label: 'Needs review',
    href: '/knowledge/review',
    description: 'Changes and questions that wait for you.',
    part: 'learning',
    menu: 'main',
    available: knowledgeOn,
    routes: ['/knowledge/review'],
  },
  {
    id: 'learned',
    label: 'What the Brain learned',
    href: '/brain/learned',
    description: 'What {brand} learned from people, what changed and what it retired.',
    part: 'learning',
    menu: 'main',
    available: (b) => guard(b, 'brain_learned'),
    routes: ['/brain/learned'],
  },
  {
    id: 'score',
    label: 'Brain Score',
    href: '/knowledge/score',
    description: 'How well {brand} answers the question sets, run after run.',
    part: 'answers',
    menu: 'main',
    available: brainScoreAvailable,
    routes: ['/knowledge/score/**'],
  },
  {
    id: 'my-memory',
    label: 'My memory',
    href: '/settings/memory',
    description: 'What {brand} remembers about you. Only you see it.',
    part: 'brain',
    menu: 'stores',
    available: myMemoryOpens,
    routes: ['/settings/memory'],
    subPages: [{ label: 'My notes', href: '/settings/memory' }],
  },
  {
    id: 'company-memory',
    label: 'Company memory',
    href: '/knowledge/memory',
    description: 'What your company taught {brand}, written up as one Brain page per domain.',
    part: 'brain',
    menu: 'stores',
    available: knowledgeOn,
    routes: ['/knowledge/memory', '/knowledge/all', '/memory/items'],
    subPages: [
      {
        label: 'Brain pages',
        href: '/artifacts?origin=brain',
        available: (b) => b.nav?.can.brain_pages === true,
      },
      { label: 'All facts', href: '/knowledge/all' },
      {
        label: 'Facts that reach you',
        href: '/memory/items',
        available: (b) => guard(b, 'corporate_memory_v2'),
      },
    ],
  },
  {
    id: 'semantic-layer',
    label: 'Semantic layer',
    href: '/knowledge/definitions',
    description: 'What your numbers and words mean, on data you can open.',
    part: 'brain',
    menu: 'stores',
    available: knowledgeOn,
    routes: ['/knowledge/definitions/**', '/semantic-layer/**'],
    subPages: [
      { label: 'Metrics', href: '/knowledge/definitions?kind=Metric' },
      { label: 'Terms', href: '/knowledge/definitions?kind=Term' },
      { label: 'Models', href: '/semantic-layer' },
      { label: 'Certified queries', href: '/knowledge/definitions?kind=Certified%20query' },
    ],
  },
  {
    id: 'domains',
    label: 'Your domains',
    href: '/knowledge/subjects',
    description: 'What {brand} knows in each domain: its facts, metrics and terms.',
    part: 'brain',
    menu: 'domains',
    available: knowledgeOn,
    routes: ['/knowledge/subjects/$subject'],
  },
  {
    id: 'data',
    label: 'Data you can query',
    href: '/library?view=data',
    description: 'Data packages you can query, in the Library.',
    part: 'brain',
    available: knowledgeOn,
    routes: [],
    subPages: [{ label: 'Library › Data packages', href: '/library?view=data' }],
  },
  {
    id: 'skills',
    label: 'Your skills',
    href: '/marketplace?view=skills',
    description: 'How {brand} does certain jobs for you, in the Marketplace.',
    part: 'brain',
    available: knowledgeOn,
    routes: [],
    subPages: [{ label: 'Marketplace › Skills', href: '/marketplace?view=skills' }],
  },
  {
    id: 'documents',
    label: 'Documents',
    href: '/library?view=files',
    description: 'Files {brand} can read when it answers, in the Library.',
    part: 'brain',
    available: knowledgeOn,
    routes: [],
    subPages: [{ label: 'Library › Documents', href: '/library?view=files' }],
  },
  {
    id: 'session-analysis',
    label: 'Session analysis',
    href: '/admin/session-analysis',
    description: 'Conversations on every surface: what people asked and how it went.',
    part: 'conversations',
    adminOnly: true,
    available: readsTranscripts,
    routes: [],
  },
  {
    id: 'improvement',
    label: 'Improvement',
    href: '/admin/improvement',
    description: 'Proposals {brand} drafted and tested, and how the loop runs.',
    part: 'learning',
    adminOnly: true,
    available: (b) => isAdmin(b) && guard(b, 'corporate_memory_v2'),
    routes: [],
    subPages: [
      { label: 'Open questions', href: '/admin/improvement/questions' },
      { label: 'Conflicts', href: '/admin/improvement/conflicts' },
      { label: 'Source gaps', href: '/admin/improvement/source-gaps' },
      { label: 'Data requests', href: '/admin/improvement/data-requests' },
      { label: 'Loop health', href: '/admin/improvement/health' },
      { label: 'Impact', href: '/admin/improvement/impact' },
      { label: 'Topic Findings', href: '/admin/improvement/findings' },
    ],
  },
  {
    id: 'ontology',
    label: 'Ontology',
    href: '/admin/ontology',
    description: 'The kinds of things on the Map and how they relate.',
    part: 'brain',
    adminOnly: true,
    available: isAdmin,
    routes: [],
  },
  {
    id: 'knowledge-digests',
    label: 'Knowledge digests',
    href: '/admin/knowledge-digests',
    description: 'Summaries of company knowledge sent to people on a schedule.',
    part: 'brain',
    adminOnly: true,
    available: (b) => isAdmin(b) && guard(b, 'knowledge_digests'),
    routes: [],
  },
  {
    id: 'semantic-layer-health',
    label: 'Semantic layer health',
    href: '/admin/semantic-layer',
    description: 'Coverage and health findings across the semantic layer.',
    part: 'brain',
    adminOnly: true,
    available: isAdmin,
    routes: [],
  },
  {
    id: 'semantic-sources',
    label: 'Semantic sources',
    href: '/admin/semantic-sources',
    description: 'Where the semantic layer documents come from.',
    part: 'brain',
    adminOnly: true,
    available: isAdmin,
    routes: [],
  },
  {
    id: 'admin-brain',
    label: 'Brain',
    href: '/admin/brain',
    description: 'Brain health and the whole Brain, part by part, for admins.',
    home: 'admin',
    adminOnly: true,
    available: isAdmin,
    routes: ['/admin/brain'],
  },
  {
    id: 'decisions',
    label: 'Decisions',
    href: '/knowledge/decisions',
    description: 'What your company agreed. {brand} follows these before anything else.',
    part: 'brain',
    available: (b) => knowledgeOn(b) && decisionsAvailable(b),
    routes: ['/knowledge/decisions'],
    hidden: 'Decisions stay off the Brain menu and map until the product owner brings them back.',
  },
  {
    id: 'topics',
    label: 'Topics',
    href: '/knowledge/topics',
    description: 'Everything {brand} knows about one subject, gathered in one place.',
    part: 'brain',
    available: knowledgeOn,
    routes: ['/knowledge/topics/**'],
    hidden: 'The Brain has no Topic page on the menu or map; old topic links keep working.',
  },
]

const segments = (path: string) => path.split('/').filter(Boolean)

export function routeMatches(pattern: string, path: string): boolean {
  const want = segments(pattern)
  const got = segments(path)
  const deep = want[want.length - 1] === '**'
  const fixed = deep ? want.slice(0, -1) : want
  if (deep ? got.length < fixed.length : got.length !== fixed.length) return false
  return fixed.every((part, i) => part === got[i] || part.startsWith('$'))
}

export const ownerOf = (path: string): BrainPage | undefined =>
  BRAIN_PAGES.find((page) => page.routes.some((pattern) => routeMatches(pattern, path)))

export const onMap = (page: BrainPage) => page.part !== undefined && page.hidden === undefined

export const shownTo = (page: BrainPage, bootstrap: BrainBootstrap) =>
  page.hidden === undefined && page.available(bootstrap)

export function menuPages(group: BrainMenuGroup, bootstrap: BrainBootstrap): BrainPage[] {
  return BRAIN_PAGES.filter(
    (page) => page.menu === group && !page.adminOnly && shownTo(page, bootstrap),
  )
}

export interface MapPart {
  part: BrainPart
  title: string
  step: string
  pages: BrainPage[]
}

export const withBrand = (text: string, brand: string) => text.replaceAll('{brand}', brand)

export function brainMap(bootstrap: BrainBootstrap, admin: boolean): MapPart[] {
  const brand = brandNames(bootstrap.instance).short
  return BRAIN_PARTS.map((part) => ({
    part,
    title: withBrand(admin ? part.adminTitle : part.title, brand),
    step: withBrand(admin ? part.adminStep : part.step, brand),
    pages: BRAIN_PAGES.filter(
      (page) =>
        page.part === part.id &&
        onMap(page) &&
        (admin || !page.adminOnly) &&
        page.available(bootstrap),
    ).map((page) => ({ ...page, description: withBrand(page.description, brand) })),
  })).filter((column) => column.pages.length > 0)
}

export const subPagesOf = (page: BrainPage, bootstrap: BrainBootstrap): BrainSubPage[] =>
  (page.subPages ?? []).filter((sub) => !sub.available || sub.available(bootstrap))

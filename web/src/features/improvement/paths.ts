import type { Bootstrap } from '../../bootstrap'
import { sectionTabsFor } from '../../bootstrap'
import type { NoteAction, OverflowMenuItem, SectionTab } from '../../patterns'
import { settingAnchor } from '../../patterns/settingsParts'

export const IMPROVEMENT_PATH = '/admin/improvement'
export const ITEMS_PATH = `${IMPROVEMENT_PATH}/items`
export const CONFLICTS_PATH = `${IMPROVEMENT_PATH}/conflicts`
export const SOURCE_GAPS_PATH = `${IMPROVEMENT_PATH}/source-gaps`
export const QUESTIONS_PATH = `${IMPROVEMENT_PATH}/questions`
export const HEALTH_PATH = `${IMPROVEMENT_PATH}/health`
export const IMPACT_PATH = `${IMPROVEMENT_PATH}/impact`
export const FINDINGS_PATH = `${IMPROVEMENT_PATH}/findings`

const ADMIN_ONLY_TABS = new Set([
  SOURCE_GAPS_PATH,
  QUESTIONS_PATH,
  HEALTH_PATH,
  IMPACT_PATH,
  FINDINGS_PATH,
])

export function proposalPath(id: string): string {
  return `${IMPROVEMENT_PATH}/proposals/${encodeURIComponent(id)}`
}

export function userPath(id: string): string {
  return `/admin/users/${encodeURIComponent(id)}`
}

export function itemPath(id: string): string {
  return `${ITEMS_PATH}/${encodeURIComponent(id)}`
}

export interface ReviewRoles {
  isAdmin: boolean
  curator: boolean
  metricOwner: boolean
  curatorTools: boolean
  curatedDomainIds: readonly string[]
}

export function reviewRoles(bootstrap: Bootstrap): ReviewRoles {
  const isAdmin = bootstrap.user.is_admin
  const roles = bootstrap.memory_review
  return {
    isAdmin,
    curator: roles ? roles.curator : true,
    metricOwner: roles ? roles.metric_owner : false,
    curatorTools: roles?.curator_tools === true,
    curatedDomainIds: roles?.curated_domain_ids ?? [],
  }
}

export function improvementTabs(bootstrap: Bootstrap, path: string): SectionTab[] {
  const tabs = sectionTabsFor(bootstrap, path)
  const roles = reviewRoles(bootstrap)
  return tabs.filter(
    (tab) =>
      (tab.href !== FINDINGS_PATH || topicFindingsOn(bootstrap)) &&
      (tab.href === IMPROVEMENT_PATH ||
        (roles.curator &&
          (roles.isAdmin ||
            !ADMIN_ONLY_TABS.has(tab.href) ||
            (roles.curatorTools && tab.href === QUESTIONS_PATH)))),
  )
}

export function topicFindingsOn(bootstrap: Bootstrap): boolean {
  return bootstrap.memory_review?.topic_findings === true
}

export function questionLink(origin: string, questionId: string): string {
  return `${origin}${QUESTIONS_PATH}?open=${encodeURIComponent(questionId)}`
}

export const EMBEDDINGS_ACTIONS: NoteAction[] = [
  {
    label: 'How to fix it',
    href: '/documentation/admin-guide#memory-search-without-embeddings',
  },
  {
    label: 'Topic grouping setting',
    href: `/admin/server-config/knowledge#${settingAnchor('session_analysis.clustering.enabled')}`,
  },
]

export const REVIEW_GUIDE_MENU: OverflowMenuItem[] = [
  { label: 'How review works', href: '/documentation/corporate-memory#how-knowledge-gets-added' },
]

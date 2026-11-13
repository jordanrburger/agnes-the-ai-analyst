import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import { readClipboardText } from '../../patterns/useCopy'
import type { components } from '../../api/schema'

export type ContributedSkill = components['schemas']['ContributedSkillResponse']

const FALLBACK_GROUPS = [
  { name: 'Admin', label: 'Admin' },
  { name: 'Everyone', label: 'Everyone' },
]
const SKILL_FRAGMENT = '#skill='

export interface ContributeSkillPage {
  groups: { name: string; label: string }[]
  prefill: string
  clipboardBlocked: boolean
}

export function contributeSkillApi(api: ApiClient) {
  return {
    groups: async (): Promise<{ name: string; label: string }[]> => {
      const groups = await unwrap(api.GET('/api/admin/groups'))
      const named = groups.map((g) => ({ name: g.name, label: g.display_name || g.name }))
      return named.length > 0 ? named : FALLBACK_GROUPS
    },
    publish: (skillMd: string, grantGroup: string): Promise<ContributedSkill> =>
      unwrap(
        api.POST('/api/admin/contributed-skills', {
          body: { skill_md: skillMd, grant_group: grantGroup },
        }),
      ),
    remove: (pluginName: string): Promise<unknown> =>
      unwrap(
        api.DELETE('/api/admin/contributed-skills/{name}', {
          params: { path: { name: pluginName } },
        }),
      ),
  }
}

export type ContributeSkillApi = ReturnType<typeof contributeSkillApi>

export function skillFromFragment(location: Location, history: History): string {
  if (!location.hash.startsWith(SKILL_FRAGMENT)) return ''
  try {
    const b64 = decodeURIComponent(location.hash.slice(SKILL_FRAGMENT.length))
    const text = new TextDecoder().decode(Uint8Array.from(atob(b64), (c) => c.charCodeAt(0)))
    history.replaceState(history.state, '', location.pathname + location.search)
    return text
  } catch {
    return ''
  }
}

export async function skillFromClipboard(): Promise<{ text: string; blocked: boolean }> {
  try {
    return { text: await readClipboardText(), blocked: false }
  } catch {
    return { text: '', blocked: true }
  }
}

export async function loadContributeSkillPage(
  client: ContributeSkillApi,
): Promise<ContributeSkillPage> {
  const groups = await client.groups()
  const fromFragment = skillFromFragment(window.location, window.history)
  if (fromFragment.trim()) return { groups, prefill: fromFragment, clipboardBlocked: false }
  if (new URLSearchParams(window.location.search).get('prefill') !== '1') {
    return { groups, prefill: '', clipboardBlocked: false }
  }
  const clipboard = await skillFromClipboard()
  return { groups, prefill: clipboard.text, clipboardBlocked: clipboard.blocked }
}

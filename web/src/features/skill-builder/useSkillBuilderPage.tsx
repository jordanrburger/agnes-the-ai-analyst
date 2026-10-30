import { useEffect } from 'react'
import type { ApiClient } from '../../api/client'
import type { Bootstrap } from '../../bootstrap'
import { homeFor, type BuilderType } from './types'
import { useConversation } from './useConversation'
import { useSkillBuilder } from './useSkillBuilder'
import { useSkillBuilderShell } from './useSkillBuilderShell'

export function useSkillBuilderPage(
  api: ApiClient,
  bootstrap: Bootstrap,
  search: { type?: BuilderType; edit?: string },
) {
  const pluginsNext = bootstrap.switches?.plugins_destination === true
  const home = homeFor(bootstrap.switches?.named_browse_destinations === true, pluginsNext)
  const builder = useSkillBuilder({
    api,
    userId: bootstrap.user.id ?? '',
    isAdmin: bootstrap.user.is_admin,
    home,
    pluginsNext,
    initialType: search.type,
    editId: search.edit,
  })
  const conversation = useConversation(builder)
  const strayVisit = !search.edit && builder.type === null
  useEffect(() => {
    if (strayVisit) window.location.replace(home.href)
  }, [strayVisit, home.href])
  return useSkillBuilderShell(builder, conversation, home, pluginsNext ? 'Plugins' : 'Library')
}

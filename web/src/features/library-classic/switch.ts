import { useRouter } from '@tanstack/react-router'
import type { Bootstrap } from '../../bootstrap'

export const pluginsDestinationOn = (bootstrap?: Pick<Bootstrap, 'switches'>): boolean =>
  bootstrap?.switches?.plugins_destination === true

export function usePluginsDestination(): boolean {
  const context = useRouter().options.context as { bootstrap?: Bootstrap } | undefined
  return pluginsDestinationOn(context?.bootstrap)
}

export const connectionsHref = (pluginsOn: boolean): string =>
  pluginsOn ? '/plugins?view=connections' : '/library?view=connections'

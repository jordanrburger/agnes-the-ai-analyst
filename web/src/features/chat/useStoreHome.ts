import { useRouter } from '@tanstack/react-router'
import type { Bootstrap } from '../../bootstrap'
import { homeFor } from '../skill-builder/types'

export const storeHomeLabel = (bootstrap?: Pick<Bootstrap, 'switches'>): string =>
  homeFor(
    bootstrap?.switches?.named_browse_destinations === true,
    bootstrap?.switches?.plugins_destination === true,
  ).label

export function useStoreHomeLabel(): string {
  const context = useRouter().options.context as { bootstrap?: Bootstrap } | undefined
  return storeHomeLabel(context?.bootstrap)
}

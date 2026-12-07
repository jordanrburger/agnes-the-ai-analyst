import { useMutation } from '@tanstack/react-query'
import { useRouteContext } from '@tanstack/react-router'
import { toast } from '../../patterns/toast'
import { navPinsApi } from './api'
import type { NavPinTarget } from './types'
import { useRefreshNavPins } from './useNavPins'

export function usePinMutations() {
  const { api } = useRouteContext({ from: '__root__' })
  const client = navPinsApi(api)
  const refresh = useRefreshNavPins()

  const create = useMutation({
    mutationFn: (input: { target: NavPinTarget; name: string }) => client.create(input.target),
    onSuccess: (_pin, input) => {
      void refresh()
      toast.success(`Pinned ${input.name} to the menu`)
    },
  })

  const remove = useMutation({
    mutationFn: (input: { id: string; target: NavPinTarget; name: string; undo?: boolean }) =>
      client.remove(input.id),
    onSuccess: (_result, input) => {
      void refresh()
      if (input.undo === false) {
        toast.success(`Unpinned ${input.name}`)
        return
      }
      toast.success(`Unpinned ${input.name}`, {
        action: {
          label: 'Undo',
          onClick: () => create.mutate({ target: input.target, name: input.name }),
        },
      })
    },
  })

  return { create, remove }
}

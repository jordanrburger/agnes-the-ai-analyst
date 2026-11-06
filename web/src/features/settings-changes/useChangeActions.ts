import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { toast } from '../../patterns/toast'
import { changeErrorText, type SettingsChange, type SettingsChangesClient } from './api'

type Action = 'undo' | 'confirm' | 'decline'

const DONE: Record<Action, string> = {
  undo: 'Change undone.',
  confirm: 'Change applied.',
  decline: 'Change declined. Nothing was changed.',
}

export function useSettingsChange(client: SettingsChangesClient, id: string) {
  const queryClient = useQueryClient()
  const query = useQuery({
    queryKey: ['settings-changes', id],
    queryFn: () => client.detail(id),
    retry: false,
  })
  const act = useMutation({
    mutationFn: (action: Action) => client[action](id),
    onSuccess: (row: SettingsChange, action) => {
      queryClient.setQueryData(['settings-changes', id], row)
      toast.success(DONE[action])
    },
    onError: (error: unknown) => toast.error(changeErrorText(error)),
    onSettled: () => {
      void queryClient.invalidateQueries({ queryKey: ['agents-index'] })
      void queryClient.invalidateQueries({ queryKey: ['chat', 'agents'] })
    },
  })
  return { query, act }
}

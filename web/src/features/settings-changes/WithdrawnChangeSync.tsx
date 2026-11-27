import { useQueryClient } from '@tanstack/react-query'
import { useEffect } from 'react'

export function WithdrawnChangeSync({ changeId }: { changeId: string }) {
  const queryClient = useQueryClient()
  useEffect(() => {
    void queryClient.invalidateQueries({ queryKey: ['settings-changes', changeId] })
  }, [queryClient, changeId])
  return null
}

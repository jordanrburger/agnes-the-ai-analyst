import { NATIVE_SKILLS_QUERY } from '../marketplace-detail/nativeSkills'
import { displayName } from './display'
import { toast } from '../../patterns/toast'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { KEYS, type LibraryClient } from './api'
import {
  AVAILABLE,
  IN_STACK,
  type Entry,
  type LibraryDestinationKey,
  type LibraryPage,
  type LibraryRow,
} from './types'

export function withStackState(row: LibraryRow, next: boolean): LibraryRow {
  const access = row.access as {
    actions?: Record<string, { available: boolean; reason: string | null; label: string | null }>
  }
  const page = row.page
  return {
    ...row,
    page: { ...page, stack_state: next ? IN_STACK : AVAILABLE },
    access: {
      ...row.access,
      member: next,
      actions: {
        ...access.actions,
        add: {
          available: !next,
          reason: next ? 'already_member' : null,
          label: next ? null : page.stack_action || null,
        },
        remove: {
          available: next,
          reason: next ? null : 'not_member',
          label: next ? page.stack_undo || null : null,
        },
      },
    },
  }
}

export function withMembership(
  page: LibraryPage | undefined,
  key: string,
  next: boolean,
): LibraryPage | undefined {
  if (!page) return page
  let changed = false
  const sections = page.sections.map((section) => ({
    ...section,
    rows: section.rows.map((row) => {
      if (row.key !== key) return row
      changed = true
      return withStackState(row, next)
    }),
  }))
  if (!changed) return page
  const inStack = sections.reduce(
    (n, s) => n + s.rows.filter((r) => r.page.stack_state === IN_STACK).length,
    0,
  )
  return { ...page, sections, counts: { ...page.counts, in_stack: inStack } }
}

const failure = (error: unknown) =>
  error instanceof Error ? error.message : 'Something went wrong'

export interface LibraryActions {
  toggleAgents: (entry: Entry, next: boolean) => void
  makePrivate: (entry: Entry) => Promise<void>
  moveFile: (fileId: string, sourceId: string, target: Entry) => Promise<boolean>
  refresh: () => Promise<void>
  stackPending: boolean
}

export function useLibraryActions(
  client: LibraryClient,
  destination?: LibraryDestinationKey,
): LibraryActions {
  const queryClient = useQueryClient()
  const pageKey = KEYS.page(destination)
  const refresh = () => queryClient.invalidateQueries({ queryKey: KEYS.all })

  const stack = useMutation({
    mutationFn: ({ entry, next }: { entry: Entry; next: boolean }) =>
      client.setMembership(entry.kind, entry.id, next),
    onMutate: async ({ entry, next }) => {
      await queryClient.cancelQueries({ queryKey: pageKey })
      queryClient.setQueryData<LibraryPage | undefined>(pageKey, (page) =>
        withMembership(page, entry.key, next),
      )
    },
    onError: (error, { entry, next }) => {
      queryClient.setQueryData<LibraryPage | undefined>(pageKey, (page) =>
        withMembership(page, entry.key, !next),
      )
      toast.error(
        next ? `${entry.name} could not be added` : `${entry.name} could not be removed`,
        { description: failure(error) },
      )
    },
    onSuccess: (_data, { entry, next }) => {
      const undoLabel = next ? entry.page.stack_undo : entry.page.stack_action
      toast.success(
        next
          ? `Added ${displayName(entry)} to your agents`
          : `Removed ${displayName(entry)} from your agents`,
        {
          action: {
            label: undoLabel || 'Undo',
            onClick: () => stack.mutate({ entry, next: !next }),
          },
        },
      )
    },
    onSettled: () => {
      void refresh()
      void queryClient.invalidateQueries({ queryKey: NATIVE_SKILLS_QUERY })
    },
  })

  const privacy = useMutation({
    mutationFn: (entry: Entry) => client.makePrivate(entry.id),
    onSuccess: (_data, entry) => {
      toast.success(`${entry.name} is private now`)
      void refresh()
    },
    onError: (error) => toast.error('Could not make it private', { description: failure(error) }),
  })

  const move = useMutation({
    mutationFn: ({
      fileId,
      sourceId,
      target,
    }: {
      fileId: string
      sourceId: string
      target: Entry
    }) => client.moveFile(sourceId, fileId, target.id),
    onSuccess: (_data, { target }) => {
      toast.success(`Moved into ${target.name}`)
      void refresh()
    },
    onError: (error) => toast.error('Could not move that file', { description: failure(error) }),
  })

  return {
    toggleAgents: (entry, next) => stack.mutate({ entry, next }),
    makePrivate: async (entry) => {
      await privacy.mutateAsync(entry).catch(() => undefined)
    },
    moveFile: (fileId, sourceId, target) =>
      move.mutateAsync({ fileId, sourceId, target }).then(
        () => true,
        () => false,
      ),
    refresh,
    stackPending: stack.isPending,
  }
}

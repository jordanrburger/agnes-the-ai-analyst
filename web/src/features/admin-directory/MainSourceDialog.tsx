import { Button } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { CollapsibleList, DialogShell, StateView } from '../../patterns'
import { pluralize } from '../../patterns/pluralize'
import { toast } from '../../patterns/toast'
import { PEOPLE_KEY } from '../people/api'
import { ADMIN_DIRECTORY_KEY, directoryFailure, failureCode } from './api'
import {
  mainSourceLines,
  mainSourceKey,
  previewMainSource,
  setMainSource,
  type MainSourcePerson,
} from './mainSource'

export interface MainSourceDialogProps {
  source: string | null
  current: string | null
  onClose: () => void
}

export const STALE_PREVIEW = 'Something changed since this preview. Preview again.'

const moreThanSample = (rest: number) => `and ${pluralize(rest, 'more person', 'more people')}`

function personItem(person: MainSourcePerson) {
  const change = person.new_email
    ? `New primary email: ${person.new_email}`
    : person.before || person.after
      ? `${person.before ?? 'none'} → ${person.after ?? 'none'}`
      : undefined
  return {
    id: person.person_id,
    summary: person.name ? `${person.name} · ${person.email}` : person.email,
    detail: change,
  }
}

export function MainSourceDialog({ source, current, onClose }: MainSourceDialogProps) {
  const queryClient = useQueryClient()
  const [error, setError] = useState<string | undefined>()
  const preview = useQuery({
    queryKey: [...mainSourceKey, 'preview', source],
    queryFn: () => previewMainSource(source),
    gcTime: 0,
    staleTime: Infinity,
    retry: false,
  })
  const plan = preview.data
  const apply = useMutation({
    mutationFn: (planId: string) => setMainSource(source, planId),
    meta: { success: { inPlace: true }, errorShownInline: true },
    onSuccess: () => {
      toast.success(
        source
          ? `${source} is the main source.`
          : 'No main source: Okta, Google and Microsoft add people again.',
      )
      void queryClient.invalidateQueries({ queryKey: ADMIN_DIRECTORY_KEY })
      void queryClient.invalidateQueries({ queryKey: PEOPLE_KEY })
      onClose()
    },
    onError: (failure) =>
      setError(
        failureCode(failure) === 'main_source_plan_stale'
          ? STALE_PREVIEW
          : directoryFailure(failure),
      ),
  })
  const stale = error === STALE_PREVIEW
  const lines = plan ? mainSourceLines(plan) : []
  const action = source ? `Make ${source} the main source` : 'Stop using a main source'
  return (
    <DialogShell
      open
      size="large"
      title={source ? `Make ${source} the main source?` : 'Stop using a main source?'}
      body={
        current && source
          ? `${current} stops being the main source; ${source} takes its place.`
          : undefined
      }
      error={error}
      onDismiss={() => {
        if (!apply.isPending) onClose()
      }}
      actions={
        <>
          <Button type="button" variant="invisible" disabled={apply.isPending} onClick={onClose}>
            Cancel
          </Button>
          {stale ? (
            <Button
              type="button"
              onClick={() => {
                setError(undefined)
                void preview.refetch()
              }}
            >
              Preview again
            </Button>
          ) : (
            <Button
              type="button"
              disabled={!plan || preview.isFetching}
              disabledReason={
                !plan
                  ? 'The preview has not loaded yet'
                  : preview.isFetching
                    ? 'The preview is being worked out again'
                    : undefined
              }
              isLoading={apply.isPending}
              onClick={() => {
                if (!plan) return
                setError(undefined)
                apply.mutate(plan.plan_id)
              }}
            >
              {action}
            </Button>
          )}
        </>
      }
    >
      {preview.isError && (
        <StateView
          state="failed"
          size="inline"
          title="The preview did not load"
          message={directoryFailure(preview.error)}
          action={
            <Button type="button" variant="secondary" onClick={() => void preview.refetch()}>
              Try again
            </Button>
          }
        />
      )}
      {preview.isPending && (
        <StateView state="loading" size="inline" message="Working out what would change…" />
      )}
      {plan && lines.length === 0 && (
        <p className="tw:m-0 tw:text-sm">Nobody leaves, returns or changes.</p>
      )}
      {lines.map((line) => (
        <div key={line.key} className="tw:flex tw:flex-col tw:gap-2">
          <p className="tw:m-0 tw:text-sm">{line.sentence}</p>
          <CollapsibleList
            search={{
              debt: 'The preview returns a sample of at most 20 people per change and has no search over the rest.',
            }}
            label={line.sentence}
            items={line.group.sample.map(personItem)}
            initialCount={5}
          />
          {line.group.count > line.group.sample.length && (
            <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
              {moreThanSample(line.group.count - line.group.sample.length)}
            </p>
          )}
        </div>
      ))}
    </DialogShell>
  )
}

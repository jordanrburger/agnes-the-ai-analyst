import { Button } from '@keboola/design'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useMemo, useState } from 'react'
import { ApiError } from '../../api/errors'
import type { ApiClient } from '../../api/client'
import { Note } from '../../patterns'
import { useFormSections } from '../../patterns/FormPage'
import { SectionCard } from '../../patterns/SectionCard'
import { toast } from '../../patterns/toast'
import { workflowsApi } from './api'
import { staleBaseHead } from './definitionCheck'
import { workflowError } from './errors'
import { ALL_OF, LIST_KEY, READINESS_ALL, SHOW_KEY } from './keys'
import type { WorkflowShow } from './types'
import { useDefinitionDraft } from './useDefinitionDraft'

export interface EditStart {
  from: number
  yaml: string
  head: number
}

export function refusalOf(error: unknown): string {
  if (error instanceof ApiError && error.status === 403) {
    const detail = error.detail as { error?: string } | undefined
    return detail?.error === 'not_eligible'
      ? 'Only an admin can change an instance workflow, so nothing was saved.'
      : 'You can no longer change this workflow, so nothing was saved. Ask its owner to make you an Editor.'
  }
  return `Nothing was saved: ${workflowError(error)}`
}

export function savedText(version: number, active: number | null | undefined): string {
  return active
    ? `Version ${version} saved. Version ${active} still runs until you activate the new one.`
    : `Version ${version} saved. Nothing runs until you activate it.`
}

export function DefinitionEditor({
  api,
  show,
  start,
  onCancel,
  onSaved,
}: {
  api: ApiClient
  show: WorkflowShow
  start: EditStart
  onCancel: () => void
  onSaved: (version: number) => void
}) {
  const client = useMemo(() => workflowsApi(api), [api])
  const queryClient = useQueryClient()
  const forms = useFormSections()
  const id = show.artifact_id
  const [base, setBase] = useState({ version: start.head, yaml: start.yaml, label: start.from })
  const [conflict, setConflict] = useState<number | null>(null)
  const [refusal, setRefusal] = useState<string | null>(null)
  const draft = useDefinitionDraft({
    client,
    initial: start.yaml,
    instance: show.instance === true,
    label: 'Definition (YAML)',
    compareTo: base.yaml,
    compareLabel: `Show changes since version ${base.label}`,
  })
  const refresh = () => {
    void queryClient.invalidateQueries({ queryKey: SHOW_KEY(id) })
    void queryClient.invalidateQueries({ queryKey: [...ALL_OF(id), 'version'] })
    void queryClient.invalidateQueries({ queryKey: READINESS_ALL(id) })
    void queryClient.invalidateQueries({ queryKey: LIST_KEY })
  }
  const save = useMutation({
    mutationFn: (yaml: string) => client.saveVersion(id, yaml, base.version),
    meta: { errorShownInline: true },
    onSuccess: (saved) => {
      toast.success(savedText(saved.version_number, show.active_version))
      refresh()
      onSaved(saved.version_number)
    },
    onError: async (error, yaml) => {
      setConflict(null)
      if (draft.showSaveFailure(error, yaml)) {
        setRefusal(
          'Nothing was saved. Fix the problems shown under the definition, then save again.',
        )
        return
      }
      if (staleBaseHead(error) === null) {
        setRefusal(refusalOf(error))
        return
      }
      refresh()
      const newest = await client.show(id).then(
        (latest) => latest.version ?? null,
        () => null,
      )
      if (newest === null) {
        setRefusal(
          'Someone saved a newer version while you were editing, so nothing was saved. Copy your text, then reload the page to see their version.',
        )
        return
      }
      setRefusal(null)
      setBase({
        version: newest.version_number,
        yaml: newest.yaml ?? '',
        label: newest.version_number,
      })
      setConflict(newest.version_number)
    },
  })
  const unchanged = draft.text === base.yaml
  const blockedReason = save.isPending
    ? 'Saving the new version…'
    : (draft.blockedReason ??
      (unchanged ? `Change the definition first: it is the same as version ${base.label}.` : null))

  return (
    <SectionCard
      id="workflow-definition"
      title="Edit the definition"
      description={`Starting from version ${start.from}. Saving adds a new version; the active version does not change until you activate the new one.`}
      actions={
        <span className="tw:inline-flex tw:items-center tw:gap-2">
          <Button type="button" variant="invisible" size="small" onClick={onCancel}>
            Cancel
          </Button>
          <Button
            type="button"
            size="small"
            disabledReason={blockedReason ?? undefined}
            onClick={() => {
              setRefusal(null)
              save.mutate(draft.text)
            }}
          >
            {save.isPending ? 'Saving…' : 'Save as a new version'}
          </Button>
        </span>
      }
    >
      {conflict !== null && (
        <Note tone="warn" role="alert" heading={`Version ${conflict} was saved while you edited`}>
          Nothing was saved. Your text is still here. “Show changes since version {conflict}”
          compares it with that version; saving again adds your text after it.
        </Note>
      )}
      {refusal && (
        <Note tone="danger" role="alert" onDismiss={() => setRefusal(null)}>
          {refusal}
        </Note>
      )}
      {forms.body(
        {
          id: 'workflow-definition-edit',
          title: 'Definition',
          fields: [{ ...draft.field, inputLocked: save.isPending }],
          values: { yaml: start.yaml },
          hideSubmit: true,
          onValuesChange: draft.onValuesChange,
          onSubmit: async () => {},
        },
        `edit:${start.from}:${start.head}`,
      )}
      {draft.warnings}
      {forms.guard}
    </SectionCard>
  )
}

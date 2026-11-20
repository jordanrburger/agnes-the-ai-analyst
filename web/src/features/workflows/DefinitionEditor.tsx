import { Button } from '@keboola/design'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useEffect, useMemo, useState } from 'react'
import { ApiError } from '../../api/errors'
import type { ApiClient } from '../../api/client'
import { ConfirmAction, Note } from '../../patterns'
import { useFormSections } from '../../patterns/FormPage'
import { SectionCard } from '../../patterns/SectionCard'
import { toast } from '../../patterns/toast'
import { workflowsApi } from './api'
import { definitionProblems, staleBaseHead } from './definitionCheck'
import type { EditorStart } from './editor/useWorkflowEditor'
import { workflowError } from './errors'
import { ALL_OF, LIST_KEY, READINESS_ALL, SHOW_KEY } from './keys'
import type { Definition, EditPreview, WorkflowShow } from './types'
import { useDefinitionDraft } from './useDefinitionDraft'

const CHANGED_ID = 'workflow-definition-changed'

export interface EditStart {
  from: number
  yaml: string
  head: number
  saved?: string
}

export interface EditBase {
  version: number
  yaml: string
  label: number
}

export function handBackStart(
  base: EditBase,
  text: string,
  preview: Pick<EditPreview, 'definition'>,
): EditorStart {
  const edited = text !== base.yaml
  if (!edited && base.label === base.version) return { head: base.version, from: base.version }
  return {
    head: base.version,
    from: base.label,
    definition: preview.definition as Definition,
    edited,
  }
}

export function handBackProblem(error: unknown, text: string): string {
  const problem = definitionProblems(error, text)?.[0]
  return problem
    ? `The diagram cannot read this text yet. ${problem}`
    : `The text could not be opened in the diagram: ${workflowError(error)}`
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

export function savedText(
  version: number,
  active: number | null | undefined,
  canActivate: boolean,
): string {
  const who = canActivate ? 'you activate' : 'the owner activates'
  return active
    ? `Version ${version} saved. Version ${active} still runs until ${who} the new one.`
    : `Version ${version} saved. Nothing runs until ${who} it.`
}

export function DefinitionEditor({
  api,
  show,
  start,
  canActivate,
  onCancel,
  onSaved,
  onEditInDiagram,
}: {
  api: ApiClient
  show: WorkflowShow
  start: EditStart
  canActivate: boolean
  onCancel: () => void
  onSaved: (version: number) => void
  onEditInDiagram?: (start: EditorStart) => void
}) {
  const client = useMemo(() => workflowsApi(api), [api])
  const queryClient = useQueryClient()
  const forms = useFormSections()
  const { onDirtyChange } = forms
  const id = show.artifact_id
  const [base, setBase] = useState<EditBase>({
    version: start.head,
    yaml: start.saved ?? start.yaml,
    label: start.from,
  })
  const [conflict, setConflict] = useState<number | null>(null)
  const [refusal, setRefusal] = useState<string | null>(null)
  const [discarding, setDiscarding] = useState(false)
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
      toast.success(savedText(saved.version_number, show.active_version, canActivate))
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
  const back = useMutation({
    mutationFn: (yaml: string) =>
      client.previewEdits(id, { base_version: base.version, yaml, ops: [] }),
    meta: { errorShownInline: true, success: { inPlace: true } },
    onSuccess: (preview, yaml) => onEditInDiagram?.(handBackStart(base, yaml, preview)),
    onError: (error, yaml) => {
      setConflict(null)
      setRefusal(handBackProblem(error, yaml))
    },
  })
  const handed = onEditInDiagram !== undefined
  const unchanged = draft.text === base.yaml
  useEffect(() => {
    if (handed) onDirtyChange(CHANGED_ID, !unchanged)
  }, [onDirtyChange, handed, unchanged])
  const backBlocked = back.isPending
    ? 'Opening the diagram…'
    : save.isPending
      ? 'Saving the new version…'
      : draft.text.trim() === ''
        ? 'Write the definition first.'
        : draft.unreadable
          ? `The diagram cannot read this text yet. ${draft.unreadable}`
          : null
  const cancel = () => {
    if (handed && !unchanged) setDiscarding(true)
    else onCancel()
  }
  const blockedReason = back.isPending
    ? 'Opening the diagram…'
    : save.isPending
      ? 'Saving the new version…'
      : (draft.blockedReason ??
        (unchanged
          ? `Change the definition first: it is the same as version ${base.label}.`
          : null))

  return (
    <SectionCard
      id="workflow-definition"
      title="Edit the definition"
      description={`Starting from version ${start.from}. Saving adds a new version; the active version does not change until you activate the new one.`}
      actions={
        <span className="tw:inline-flex tw:items-center tw:gap-2">
          <Button type="button" variant="invisible" size="small" onClick={cancel}>
            Cancel
          </Button>
          {handed && (
            <Button
              type="button"
              variant="secondary"
              size="small"
              disabledReason={backBlocked ?? undefined}
              onClick={() => {
                setRefusal(null)
                back.mutate(draft.text)
              }}
            >
              Edit in the diagram
            </Button>
          )}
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
      <ConfirmAction
        open={discarding}
        title="Discard your unsaved changes?"
        body={`Your changes to version ${base.label} are not saved and will be lost.`}
        confirmLabel="Discard changes"
        cancelLabel="Keep editing"
        busy={false}
        tone="danger"
        onCancel={() => setDiscarding(false)}
        onConfirm={() => {
          setDiscarding(false)
          onDirtyChange(CHANGED_ID, false)
          onCancel()
        }}
      />
      {forms.guard}
    </SectionCard>
  )
}

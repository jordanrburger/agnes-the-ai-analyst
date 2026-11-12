import type { ExtraSave } from '../share-dialog/ShareDialog'
import { Button, Checkbox } from '@keboola/design'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useEffect, useRef, useState } from 'react'
import { Note } from '../../patterns'
import { toast } from '../../patterns/toast'
import { KEYS, type ArtifactDetail, type ArtifactDetailApi } from './api'
import { RULES, rulesOf, type RuleState } from './access'
import { humanError } from '../../api/errorMessages'

export interface CommentRulesProps {
  client: ArtifactDetailApi
  artifact: ArtifactDetail
  onDirtyChange?: (dirty: boolean) => void
  showCancel?: boolean
  register?: (entry: ExtraSave | null) => void
}

export function CommentRules({
  client,
  artifact,
  onDirtyChange,
  showCancel = false,
  register,
}: CommentRulesProps) {
  const queryClient = useQueryClient()
  const [rules, setRules] = useState<RuleState>(() => rulesOf(artifact))
  const saved = rulesOf(artifact)
  const dirty = RULES.some((rule) => rules[rule.key] !== saved[rule.key])
  useEffect(() => onDirtyChange?.(dirty), [dirty, onDirtyChange])
  const save = useMutation({
    mutationFn: () => client.updateSettings(artifact.id, rules),
    onSuccess: async () => {
      if (!register) toast.success('Collaboration settings saved')
      await queryClient.invalidateQueries({ queryKey: KEYS.detail(artifact.id), exact: true })
    },
  })
  const submit = () =>
    dirty
      ? save.mutateAsync().then(
          () => true,
          () => false,
        )
      : Promise.resolve(true)
  const latest = useRef(submit)
  latest.current = submit
  useEffect(() => {
    if (!register) return
    register({ check: () => true, save: () => latest.current() })
    return () => register(null)
  }, [register])
  return (
    <div className="tw:flex tw:flex-col tw:gap-2">
      <p className="tw:m-0 tw:font-semibold">Collaboration settings</p>
      <p className="tw:m-0 tw:text-muted-foreground">
        <strong>Passage comments</strong> — people on the page select text and comment on it.{' '}
        <strong>Document comments</strong> — a whole Markdown reply from a person or their
        assistant, often a complete suggested text. The author folds comments into a new version and
        marks them addressed.
      </p>
      {RULES.filter((rule) => rule.key in rules).map((rule) => (
        <Checkbox
          key={rule.key}
          checked={Boolean(rules[rule.key])}
          description={rule.hint}
          onCheckedChange={(checked: boolean) =>
            setRules((current) => ({ ...current, [rule.key]: checked }))
          }
        >
          {rule.label}
        </Checkbox>
      ))}
      {save.error && (
        <Note tone="danger" role="alert">
          Could not save the collaboration settings: {humanError(save.error)}
        </Note>
      )}
      {dirty && !register && (
        <div>
          <Button size="small" disabled={save.isPending} onClick={() => save.mutate()}>
            {save.isPending ? 'Saving…' : 'Save collaboration settings'}
          </Button>
          {showCancel && (
            <Button
              size="small"
              variant="invisible"
              disabled={save.isPending}
              onClick={() => setRules(saved)}
            >
              Cancel
            </Button>
          )}
        </div>
      )}
    </div>
  )
}

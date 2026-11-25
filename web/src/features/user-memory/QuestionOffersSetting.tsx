import { Button, Switch } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { SettingRow } from '../../patterns/SettingRow'
import { StateView } from '../../patterns'
import { toast } from '../../patterns/toast'
import { SectionCard } from '../../patterns/SectionCard'
import type { userMemoryApi } from './api'
import { failureText } from './format'

const KEY = ['user-memory', 'question-offers'] as const

export const QUESTION_OFFERS_LABEL = 'Ask me questions colleagues have raised'
export const QUESTION_OFFERS_HELP =
  'When your conversation is on the same topic, a question appears under an answer. At most once per conversation and 3 times a week.'

export const QuestionOffersSetting = ({
  client,
}: {
  client: Pick<ReturnType<typeof userMemoryApi>, 'questionOffers' | 'setQuestionOffers'>
}) => {
  const queryClient = useQueryClient()
  const current = useQuery({ queryKey: KEY, queryFn: () => client.questionOffers(), retry: false })
  const save = useMutation({
    mutationFn: (on: boolean) => client.setQuestionOffers(on),
    onSuccess: (on) => {
      queryClient.setQueryData(KEY, on)
      toast.success(
        on
          ? "We'll ask you colleagues' questions again."
          : "We won't ask you colleagues' questions.",
      )
    },
    onError: (e: Error) => toast(failureText(e), 'error'),
  })
  if (current.isError)
    return (
      <SectionCard id="questions" title="Questions from colleagues">
        <StateView
          state="failed"
          message="Couldn't load this setting."
          action={
            <Button size="small" variant="secondary" onClick={() => void current.refetch()}>
              Try again
            </Button>
          }
        />
      </SectionCard>
    )
  if (current.data === null || current.data === undefined) return null
  return (
    <SectionCard id="questions" title="Questions from colleagues">
      <SettingRow
        label={QUESTION_OFFERS_LABEL}
        description={QUESTION_OFFERS_HELP}
        disabled={save.isPending}
        control={({ controlId, descriptionId }) => (
          <Switch
            id={controlId}
            aria-describedby={descriptionId}
            checked={current.data === true}
            disabled={save.isPending}
            onCheckedChange={(next) => save.mutate(next === true)}
          />
        )}
      />
    </SectionCard>
  )
}

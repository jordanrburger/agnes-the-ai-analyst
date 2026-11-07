import { Badge, Checkbox, Kbd, RadioGroup, type QuestionOption } from '@keboola/design'

const OptionLabel = ({ option, digit }: { option: QuestionOption; digit: number }) => (
  <span className="tw:inline-flex tw:items-center tw:gap-2">
    <Kbd aria-hidden>{digit}</Kbd>
    {option.label}
    {option.badge && (
      <Badge variant="pill" color="green-inverse">
        {option.badge}
      </Badge>
    )}
  </span>
)

export const ClarifyOptions = ({
  question,
  options,
  multi,
  chosen,
  disabled,
  onPick,
}: {
  question: string
  options: readonly QuestionOption[]
  multi: boolean
  chosen: readonly string[]
  disabled: boolean
  onPick: (id: string) => void
}) =>
  multi ? (
    <div role="group" aria-label={question} className="tw:flex tw:flex-col tw:gap-3">
      {options.map((option, index) => (
        <Checkbox
          key={option.id}
          variant="boxed"
          checked={chosen.includes(option.id)}
          onCheckedChange={() => onPick(option.id)}
          description={option.description}
          disabled={disabled}
        >
          <OptionLabel option={option} digit={index + 1} />
        </Checkbox>
      ))}
    </div>
  ) : (
    <RadioGroup
      variant="radio-block"
      orientation="vertical"
      aria-label={question}
      value={chosen[0] ?? null}
      onValueChange={onPick}
      disabled={disabled}
    >
      {options.map((option, index) => (
        <RadioGroup.Item key={option.id} value={option.id} description={option.description}>
          <OptionLabel option={option} digit={index + 1} />
        </RadioGroup.Item>
      ))}
    </RadioGroup>
  )

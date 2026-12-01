import { Checkbox, FormGroup, Label, Textarea } from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import { Note, StateView } from '../../../patterns'
import { collabKeys, type CollabClient, type HarnessScope } from './collabApi'
import { NO_DECISION_FUNCTION, SCOPE_HELP, collabErrorText } from './collabCopy'

const GUARD_RAILS_MAX = 10000

const Tick = ({
  id,
  checked,
  disabled,
  onChange,
  children,
}: {
  id: string
  checked: boolean
  disabled: boolean
  onChange: (checked: boolean) => void
  children: string
}) => (
  <Checkbox
    id={id}
    checked={checked}
    disabled={disabled}
    onCheckedChange={(next) => onChange(next === true)}
  >
    {children}
  </Checkbox>
)

export const ScopePicker = ({
  client,
  scope,
  disabled,
  onChange,
}: {
  client: CollabClient
  scope: HarnessScope
  disabled: boolean
  onChange: (scope: HarnessScope) => void
}) => {
  const options = useQuery({
    queryKey: collabKeys.options,
    queryFn: client.options,
    retry: false,
    meta: { errorShownInline: true },
  })
  const picked = new Set(scope.connections ?? [])
  const toggle = (id: string, on: boolean) => {
    const next = new Set(picked)
    if (on) next.add(id)
    else next.delete(id)
    onChange({ ...scope, connections: [...next].sort() })
  }
  return (
    <fieldset className="tw:m-0 tw:flex tw:flex-col tw:gap-2 tw:border-0 tw:p-0">
      <legend className="tw:mb-1 tw:text-sm tw:font-semibold">What you lend</legend>
      <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">{SCOPE_HELP}</p>
      {options.data?.decision_function_ready === false && (
        <Note tone="warn">{NO_DECISION_FUNCTION}</Note>
      )}
      {options.isPending ? (
        <StateView state="loading" message="Loading what you can lend" />
      ) : options.isError ? (
        <Note tone="danger">
          {collabErrorText(options.error, 'What you can lend could not be loaded. Try again.')}
        </Note>
      ) : (
        <>
          {(options.data.connections ?? []).map((connection) => (
            <Tick
              key={connection.id}
              id={`lend-${connection.id}`}
              checked={picked.has(connection.id)}
              disabled={disabled}
              onChange={(on) => toggle(connection.id, on)}
            >
              {`${connection.name} (${connection.tools} tools, reads only)`}
            </Tick>
          ))}
          <Tick
            id="lend-data"
            checked={scope.data ?? false}
            disabled={disabled}
            onChange={(on) => onChange({ ...scope, data: on })}
          >
            {`Your data: ${options.data.tables} tables and ${options.data.collections} collections you can read`}
          </Tick>
          <Tick
            id="lend-skills"
            checked={scope.skills ?? false}
            disabled={disabled}
            onChange={(on) => onChange({ ...scope, skills: on })}
          >
            {`Your Store skills (${options.data.skills})`}
          </Tick>
        </>
      )}
    </fieldset>
  )
}

export const GuardRailsField = ({
  id,
  value,
  disabled,
  error,
  onChange,
}: {
  id: string
  value: string
  disabled: boolean
  error?: string
  onChange: (value: string) => void
}) => (
  <FormGroup state={error ? 'error' : 'default'}>
    <Label htmlFor={id}>Your guard rails</Label>
    <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
      In your own words, what the session may use your things for, and what never. Every use is
      checked against them first, and every member of the session can read them.
    </p>
    <Textarea
      id={id}
      maxLength={GUARD_RAILS_MAX}
      value={value}
      onValueChange={onChange}
      disabled={disabled}
    />
    {error && <FormGroup.Error role="alert">{error}</FormGroup.Error>}
  </FormGroup>
)

export const ConsentTick = ({
  checked,
  disabled,
  onChange,
  text,
}: {
  checked: boolean
  disabled: boolean
  onChange: (checked: boolean) => void
  text: string
}) => (
  <Tick id="collab-consent" checked={checked} disabled={disabled} onChange={onChange}>
    {text}
  </Tick>
)

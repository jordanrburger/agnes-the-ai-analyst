import { Badge, Button, FormGroup, Label, RadioGroup, TextInput } from '@keboola/design'
import { AppLink } from '../../patterns/AppLink'
import { useId, useState } from 'react'
import {
  connectionSettingsHref,
  signInOptions,
  withheldLine,
  type AgentCredential,
  type Connection,
  type SignInMode,
  type WithheldTool,
} from './ingredients'
import { RowText } from './IngredientRow'

export interface TokenForm {
  busy: boolean
  error: string | null
  onCancel: () => void
  onSave: (value: string) => void
}

export interface ConnectionSignInProps {
  connection: Connection
  mine: boolean
  mode: SignInMode
  credential: AgentCredential | null
  canHoldToken: boolean
  pluginsNav: boolean
  withheld: WithheldTool[]
  readOnly: boolean
  form: TokenForm | null
  onOpenForm: () => void
  onRemoveToken: () => void
  onModeChange: (mode: SignInMode) => void
}

export function WithheldList({ tools }: { tools: WithheldTool[] }) {
  return (
    <>
      <RowText warn>Not available to you:</RowText>
      <ul className="tw:m-0 tw:pl-5 tw:text-sm tw:text-warning">
        {tools.map((tool, index) => (
          <li key={`${tool.tool_id ?? tool.name ?? ''}-${index}`}>{withheldLine(tool)}</li>
        ))}
      </ul>
    </>
  )
}

function TokenFormFields({
  name,
  replacing,
  form,
}: {
  name: string
  replacing: boolean
  form: TokenForm
}) {
  const id = useId()
  const [value, setValue] = useState('')
  const [empty, setEmpty] = useState(false)
  const save = () => {
    if (!value) {
      setEmpty(true)
      return
    }
    setEmpty(false)
    form.onSave(value)
  }
  const error = empty ? 'Paste the token first.' : form.error
  return (
    <FormGroup>
      <Label htmlFor={id}>
        {replacing ? 'New token' : 'Token'} for {name}{' '}
        <em className="tw:font-normal tw:text-muted-foreground">
          — write-only: stored encrypted, never shown again
        </em>
      </Label>
      <TextInput
        id={id}
        type="password"
        autoComplete="new-password"
        placeholder="The bot token or key for this system"
        value={value}
        onValueChange={setValue}
      />
      {error && <FormGroup.Error role="alert">{error}</FormGroup.Error>}
      <div className="tw:flex tw:justify-end tw:gap-2">
        <Button variant="invisible" size="small" onClick={form.onCancel}>
          Cancel
        </Button>
        <Button size="small" disabled={form.busy} onClick={save}>
          {form.busy ? 'Saving…' : 'Save token'}
        </Button>
      </div>
    </FormGroup>
  )
}

function RecipientLine({
  mode,
  connection,
  pluginsNav,
}: {
  mode: SignInMode
  connection: Connection
  pluginsNav: boolean
}) {
  if (mode === 'owner')
    return (
      <RowText>
        Signs in with <strong>its owner’s account</strong> — here you act as them.
      </RowText>
    )
  if (mode === 'owner_only')
    return (
      <RowText>Kept to its owner — these tools are not available to you in this agent.</RowText>
    )
  return (
    <RowText>
      Signs in with <strong>your own account</strong>. If it does not work, connect your account in{' '}
      <AppLink href={connectionSettingsHref(connection.id, pluginsNav)}>
        {pluginsNav ? 'Plugins' : 'Library'}
      </AppLink>
      .
    </RowText>
  )
}

export function ConnectionSignIn({
  connection,
  mine,
  mode,
  credential,
  canHoldToken,
  pluginsNav,
  withheld,
  readOnly,
  form,
  onOpenForm,
  onRemoveToken,
  onModeChange,
}: ConnectionSignInProps) {
  const giveToken = canHoldToken && !readOnly && (
    <Button variant="secondary" size="small" onClick={onOpenForm}>
      Give the agent its own token
    </Button>
  )
  const tokenForm = form && (
    <TokenFormFields name={connection.name} replacing={!!credential} form={form} />
  )

  if (credential)
    return (
      <>
        <RowText>
          Signs in with <strong>the agent’s own token</strong> — everyone who uses this agent goes
          through it.
        </RowText>
        {!readOnly && (
          <div className="tw:flex tw:gap-2">
            <Button variant="secondary" size="small" onClick={onOpenForm}>
              Replace token
            </Button>
            <Button variant="danger" size="small" onClick={onRemoveToken}>
              Remove token
            </Button>
          </div>
        )}
        {tokenForm}
      </>
    )

  if (connection.signIn === 'shared')
    return (
      <>
        <RowText>
          Signs in with <strong>one shared login</strong> your admin set up — it works the same for
          everyone.
        </RowText>
        {giveToken}
        {tokenForm}
      </>
    )

  if (!mine)
    return (
      <>
        <RecipientLine mode={mode} connection={connection} pluginsNav={pluginsNav} />
        {withheld.length > 0 && <WithheldList tools={withheld} />}
      </>
    )

  return (
    <>
      <RowText>
        When someone you share this agent with uses {connection.name}, whose account does it use?
      </RowText>
      <RadioGroup<SignInMode>
        variant="radio-block"
        orientation="vertical"
        aria-label={`Whose account ${connection.name} uses`}
        value={mode}
        disabled={readOnly}
        onValueChange={(next) => {
          if (next !== mode) onModeChange(next)
        }}
      >
        {signInOptions(connection.name).map((option) => (
          <RadioGroup.Item key={option.mode} value={option.mode} description={option.description}>
            {option.title}
            {option.tag && (
              <>
                {' '}
                <Badge variant="pill" color="green-inverse">
                  {option.tag}
                </Badge>
              </>
            )}
          </RadioGroup.Item>
        ))}
      </RadioGroup>
      {giveToken && (
        <div className="tw:flex tw:flex-wrap tw:items-center tw:gap-2">
          <RowText>
            Or give the agent an account of its own — then everyone uses that, whatever you pick
            above.
          </RowText>
          {giveToken}
        </div>
      )}
      {tokenForm}
    </>
  )
}

import { Button, FormGroup, Label, Select, TextInput } from '@keboola/design'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useId, useState, type ReactNode } from 'react'
import { CodeBlock, ConfirmAction, CopyValue, Note, StateView } from '../../patterns'
import { BuilderItem, BuilderSection } from '../../patterns/BuilderShell'
import type { MoreApi } from '../agent-settings/moreApi'
import type { SectionChrome } from './SectionLoadFailure'
import {
  NO_POSTGRES,
  SPENDING_MESSAGES,
  TASK_EXAMPLE,
  TOKEN_DAYS,
  activeMandate,
  allowanceLine,
  blankBudget,
  createRequest,
  desktopCommands,
  editFormOf,
  isRevisionConflict,
  mandateExpiry,
  mandateHeadline,
  othersPurchases,
  paymentWindow,
  purchaseLine,
  spenderLabel,
  spenderRefs,
  spendingError,
  spendingSummary,
  updateRequest,
  withSpender,
  type BudgetForm,
  type EditForm,
  type IssuedToken,
  type Mandate,
  type Purchase,
  type SpenderRef,
  type WalletSpending,
} from '../agent-settings/spendingModel'

export interface SpendingAgent {
  id: string
  slug: string
  owner: boolean
  scoped: boolean
}

const PERIODS = [
  { value: 'none', label: 'One-off' },
  { value: 'monthly', label: 'Monthly, resets each month' },
]

const spendingKey = (agentId: string, part: string) =>
  ['agent-builder', 'spending', agentId, part] as const

function Field({
  label,
  help,
  children,
}: {
  label: string
  help?: ReactNode
  children: (id: string) => ReactNode
}) {
  const id = useId()
  return (
    <FormGroup>
      <Label htmlFor={id}>{label}</Label>
      {children(id)}
      {help && <FormGroup.Help>{help}</FormGroup.Help>}
    </FormGroup>
  )
}

async function loadPurchases(client: MoreApi, agentId: string) {
  const found: Purchase[] = []
  let cursor: string | null = null
  try {
    for (let page = 0; page < 10; page += 1) {
      const result = await client.purchases(agentId, cursor)
      found.push(...othersPurchases(result.purchases))
      cursor = result.next_cursor && !result.last_page ? result.next_cursor : null
      if (found.length >= 10 || !cursor) break
    }
  } catch {
    return { rows: found.slice(0, 10), incomplete: true }
  }
  return { rows: found.slice(0, 10), incomplete: found.length < 10 && !!cursor }
}

function BudgetFields({
  form,
  onChange,
}: {
  form: BudgetForm
  onChange: (next: BudgetForm) => void
}) {
  const periodId = useId()
  return (
    <>
      <Field label="Budget — USD">
        {(id) => (
          <TextInput
            id={id}
            value={form.amount}
            inputMode="decimal"
            placeholder="e.g. 5.00"
            autoComplete="off"
            onValueChange={(amount) => onChange({ ...form, amount })}
          />
        )}
      </Field>
      <FormGroup>
        <Label id={periodId}>Period</Label>
        <Select
          aria-labelledby={periodId}
          items={PERIODS}
          value={form.period}
          onValueChange={(value) =>
            onChange({ ...form, period: value === 'monthly' ? 'monthly' : 'none' })
          }
        />
      </FormGroup>
      <Field label="Expires">
        {(id) => (
          <TextInput
            id={id}
            type="date"
            value={form.expires}
            onValueChange={(expires) => onChange({ ...form, expires })}
          />
        )}
      </Field>
      <Field label="Per-purchase cap — optional, USD">
        {(id) => (
          <TextInput
            id={id}
            value={form.cap}
            inputMode="decimal"
            placeholder="No cap"
            autoComplete="off"
            onValueChange={(cap) => onChange({ ...form, cap })}
          />
        )}
      </Field>
      <Field
        label="What it is for"
        help="Name what is bought and from whom or why. The agent can only spend on what this describes."
      >
        {(id) => (
          <TextInput
            id={id}
            value={form.task}
            maxLength={2000}
            placeholder={`e.g. ${TASK_EXAMPLE}`}
            autoComplete="off"
            onValueChange={(task) => onChange({ ...form, task })}
          />
        )}
      </Field>
    </>
  )
}

function EditFields({ form, onChange }: { form: EditForm; onChange: (next: EditForm) => void }) {
  return (
    <>
      <Field label="Budget — USD">
        {(id) => (
          <TextInput
            id={id}
            value={form.amount}
            inputMode="decimal"
            autoComplete="off"
            onValueChange={(amount) => onChange({ ...form, amount })}
          />
        )}
      </Field>
      <Field label="Expires">
        {(id) => (
          <TextInput
            id={id}
            type="date"
            value={form.expires}
            onValueChange={(expires) => onChange({ ...form, expires })}
          />
        )}
      </Field>
      <Field label="Per-purchase cap — optional, USD">
        {(id) => (
          <TextInput
            id={id}
            value={form.cap}
            inputMode="decimal"
            placeholder="No cap"
            autoComplete="off"
            onValueChange={(cap) => onChange({ ...form, cap })}
          />
        )}
      </Field>
      <Field
        label="What it is for"
        help="Name what is bought and from whom or why. Purchases already being paid are not affected; a purchase the agent started before you update is refused and the agent retries it. Updating applies right away."
      >
        {(id) => (
          <TextInput
            id={id}
            value={form.task}
            maxLength={2000}
            autoComplete="off"
            onValueChange={(task) => onChange({ ...form, task })}
          />
        )}
      </Field>
    </>
  )
}

function SpendersBlock({
  client,
  mandate,
  busy,
  onSave,
}: {
  client: MoreApi
  mandate: Mandate
  busy: boolean
  onSave: (refs: SpenderRef[], done: () => void) => void
}) {
  const groupId = useId()
  const groups = useQuery({ queryKey: ['agent-builder', 'share-groups'], queryFn: client.groups })
  const [email, setEmail] = useState('')
  const [group, setGroup] = useState('')
  const add = (type: SpenderRef['type'], value: string, clear: () => void) => {
    const trimmed = value.trim()
    if (!trimmed) return
    const next = withSpender(mandate, type, trimmed)
    if (!next) {
      clear()
      return
    }
    onSave(next, clear)
  }
  const spenders = mandate.spenders ?? []
  return (
    <BuilderItem title="Others who may spend from this budget">
      <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
        Everything they buy counts against your allowance and this budget. A group includes people
        who join it later. Their own budget for this agent is used first.
      </p>
      {spenders.length ? (
        spenders.map((spender) => (
          <span
            key={`${spender.type}:${spender.id}`}
            className="tw:flex tw:items-center tw:justify-between tw:gap-2 tw:text-sm"
          >
            {spenderLabel(spender)}
            <Button
              variant="danger"
              size="small"
              disabled={busy}
              onClick={() =>
                onSave(
                  spenderRefs(mandate).filter(
                    (ref) => !(ref.type === spender.type && ref.id === spender.id),
                  ),
                  () => undefined,
                )
              }
            >
              Remove
            </Button>
          </span>
        ))
      ) : (
        <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
          Only you can spend from this budget.
        </p>
      )}
      <Field label="Add a person — by email">
        {(id) => (
          <TextInput
            id={id}
            value={email}
            maxLength={200}
            placeholder="name@example.com"
            autoComplete="off"
            onValueChange={setEmail}
          />
        )}
      </Field>
      <span>
        <Button
          variant="secondary"
          size="small"
          disabled={busy}
          onClick={() => add('user', email, () => setEmail(''))}
        >
          Add person
        </Button>
      </span>
      <FormGroup>
        <Label id={groupId}>Add a group</Label>
        <Select
          aria-labelledby={groupId}
          placeholder="Choose a group"
          items={(groups.data ?? [])
            .filter((target) => !target.is_everyone)
            .map((target) => ({ value: target.id, label: target.name }))}
          value={group}
          onValueChange={(value) => setGroup(value ?? '')}
        />
      </FormGroup>
      <span>
        <Button
          variant="secondary"
          size="small"
          disabled={busy}
          onClick={() => add('group', group, () => setGroup(''))}
        >
          Add group
        </Button>
      </span>
    </BuilderItem>
  )
}

function TokenBlock({ client, agent }: { client: MoreApi; agent: SpendingAgent }) {
  const daysId = useId()
  const [name, setName] = useState('desktop')
  const [days, setDays] = useState('90')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [issued, setIssued] = useState<IssuedToken | null>(null)
  const create = () => {
    const trimmed = name.trim()
    if (!trimmed) {
      setError(SPENDING_MESSAGES.invalid_name ?? '')
      return
    }
    const count = Number.parseInt(days, 10)
    if (!(count > 0)) {
      setError(SPENDING_MESSAGES.invalid_expiry ?? '')
      return
    }
    setBusy(true)
    setError('')
    client
      .createToken(agent.id, trimmed, count)
      .then((token) => {
        if (token) setIssued(token)
        else setError(spendingError(null))
      })
      .catch((failure: unknown) => setError(spendingError(failure)))
      .finally(() => setBusy(false))
  }
  return (
    <BuilderItem title="Create agent token for desktop use">
      <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
        A desktop coding agent such as Claude Code uses it with <code>agnes wallet</code> to spend
        this agent's budget.
      </p>
      {!agent.scoped ? (
        <Note tone="warn">{SPENDING_MESSAGES.agent_not_selected_mode}</Note>
      ) : issued ? (
        <>
          <Note tone="warn">
            Copy the token now. It is shown once and cannot be retrieved again.
          </Note>
          <CopyValue label="Agent token" value={issued.token} />
          <span>
            <Button
              variant="secondary"
              size="small"
              onClick={() => {
                setIssued(null)
                setName('desktop')
                setDays('90')
              }}
            >
              Done
            </Button>
          </span>
          <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
            On the desktop, in a terminal, run:
          </p>
          <CodeBlock
            label="Desktop setup commands"
            code={desktopCommands(window.location.origin, agent.slug || agent.id)}
          />
          <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
            {issued.expiresAt ? `It expires on ${issued.expiresAt.slice(0, 10)}. ` : ''}The token
            acts as this agent, never as you, and spends the budget above.
          </p>
        </>
      ) : (
        <>
          <Field label="Token name">
            {(id) => (
              <TextInput
                id={id}
                value={name}
                maxLength={200}
                autoComplete="off"
                onValueChange={setName}
              />
            )}
          </Field>
          <FormGroup>
            <Label id={daysId}>Expires after</Label>
            <Select
              aria-labelledby={daysId}
              items={TOKEN_DAYS}
              value={days}
              onValueChange={(value) => setDays(value ?? '90')}
            />
          </FormGroup>
          <span>
            <Button variant="secondary" size="small" disabled={busy} onClick={create}>
              {busy ? 'Creating…' : 'Create token'}
            </Button>
          </span>
        </>
      )}
      {error && (
        <Note tone="danger" role="alert">
          {error}
        </Note>
      )}
    </BuilderItem>
  )
}

export function SpendingSection({
  chrome,
  client,
  agent,
  wallet,
}: {
  chrome: SectionChrome
  client: MoreApi
  agent: SpendingAgent
  wallet: WalletSpending
}) {
  const queryClient = useQueryClient()
  const mandates = useQuery({
    queryKey: spendingKey(agent.id, 'mandate'),
    queryFn: async () => activeMandate(await client.mandates(agent.id), agent.id),
    retry: false,
  })
  const funding = useQuery({
    queryKey: spendingKey(agent.id, 'funding'),
    queryFn: () => client.funding(agent.id),
    enabled: !agent.owner,
    retry: false,
  })
  const shared = !agent.owner && funding.data?.source === 'shared'
  const purchases = useQuery({
    queryKey: spendingKey(agent.id, 'purchases'),
    queryFn: () => loadPurchases(client, agent.id),
    enabled: shared,
    retry: false,
  })
  const [form, setForm] = useState<BudgetForm>(() => blankBudget(Date.now()))
  const [edit, setEdit] = useState<EditForm | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [useOwn, setUseOwn] = useState(false)
  const [revoking, setRevoking] = useState(false)

  const mandate = mandates.data ?? null
  const mandateError = mandates.error ? spendingError(mandates.error) : ''
  const fundingLoading = !agent.owner && funding.isPending
  const loading = mandates.isPending || fundingLoading
  const payer = funding.data?.payer_name || 'the agent owner'
  const paidByOwner = shared && !useOwn
  const setMandate = (next: Mandate | null) =>
    queryClient.setQueryData(spendingKey(agent.id, 'mandate'), next)

  const run = (work: () => Promise<void>) => {
    setBusy(true)
    setError('')
    work()
      .catch((failure: unknown) => {
        setError(spendingError(failure))
        if (isRevisionConflict(failure)) {
          setEdit(null)
          void queryClient
            .invalidateQueries({ queryKey: spendingKey(agent.id, 'mandate') })
            .then(() => setError(SPENDING_MESSAGES.mandate_revision_conflict ?? ''))
        }
      })
      .finally(() => setBusy(false))
  }

  const create = () => {
    const request = createRequest(form, agent.id)
    if (request.error !== undefined) {
      setError(request.error)
      return
    }
    run(async () => {
      const created = await client.createMandate(request.body)
      setMandate(created)
      setForm(blankBudget(Date.now()))
      setUseOwn(false)
      if (!agent.owner)
        queryClient.setQueryData(spendingKey(agent.id, 'funding'), {
          source: 'own',
          mandate_id: created.id,
        })
    })
  }
  const update = () => {
    if (!edit || !mandate) return
    const request = updateRequest(edit, mandate)
    if (request.error !== undefined) {
      setError(request.error)
      return
    }
    run(async () => {
      setMandate(await client.updateMandate(mandate.id, request.body))
      setEdit(null)
    })
  }
  const revoke = () => {
    if (!mandate) return
    setRevoking(false)
    run(async () => {
      await client.revokeMandate(mandate.id)
      setMandate(null)
      if (!agent.owner) {
        setUseOwn(false)
        await queryClient.invalidateQueries({ queryKey: spendingKey(agent.id, 'funding') })
      }
    })
  }
  const saveSpenders = (refs: SpenderRef[], done: () => void) => {
    if (!mandate) return
    run(async () => {
      setMandate(
        await client.updateMandate(mandate.id, {
          expected_revision: mandate.revision,
          spenders: refs,
        }),
      )
      done()
    })
  }

  const errorNote = (error || mandateError) && (
    <Note tone="danger" role="alert">
      {error || mandateError}
    </Note>
  )

  const body = () => {
    if (loading) return <StateView state="loading" message="Loading budget…" />
    if (paidByOwner)
      return (
        <>
          <Note tone="neutral">
            Paid from {payer}'s budget. Your runs of this agent are paid from {payer}'s budget. You
            see your own purchases, not its balance.
          </Note>
          {funding.data?.switched_from && funding.data.notice && (
            <Note tone="warn">{funding.data.notice}</Note>
          )}
          <BuilderItem title="Your purchases from this budget">
            {!purchases.data ? (
              <StateView state="loading" message="Loading your purchases…" />
            ) : (
              <>
                {purchases.data.rows.map((row) => (
                  <p key={row.purchase_id} className="tw:m-0 tw:text-sm">
                    {purchaseLine(row)}
                  </p>
                ))}
                {!purchases.data.rows.length && !purchases.data.incomplete && (
                  <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">Nothing bought yet.</p>
                )}
                {purchases.data.incomplete && (
                  <Note tone="warn">
                    Some of your purchases could not be loaded. Reload to try again.
                  </Note>
                )}
              </>
            )}
          </BuilderItem>
          <span>
            <Button
              variant="secondary"
              onClick={() => {
                setUseOwn(true)
                setError('')
              }}
            >
              Use my own budget instead
            </Button>
          </span>
          {errorNote}
        </>
      )
    return (
      <>
        <Note tone="neutral">
          {agent.owner
            ? "This is USD spending on paid services, separate from the model token budget. This agent's agent tokens (PATs) can spend this budget. It is a standing budget: one-off, or resetting every month, until it expires or you revoke it."
            : 'This is USD spending on paid services, separate from the model token budget. This is your own budget for your runs of this agent. It is a standing budget: one-off, or resetting every month, until it expires or you revoke it.'}
        </Note>
        {!wallet.available ? (
          <Note tone="warn">{NO_POSTGRES}</Note>
        ) : !wallet.allowance ? (
          <Note tone="warn">
            You have no spending allowance yet. Ask your wallet admin to set one before you give an
            agent a budget.
          </Note>
        ) : (
          <Note tone={wallet.allowance.frozen ? 'warn' : 'neutral'}>
            {allowanceLine(wallet.allowance)}
          </Note>
        )}
        {mandate ? (
          edit ? (
            <BuilderItem title="Edit budget">
              <EditFields form={edit} onChange={setEdit} />
              <span className="tw:flex tw:gap-2">
                <Button variant="primary" disabled={busy} onClick={update}>
                  {busy ? 'Updating…' : 'Update budget'}
                </Button>
                <Button
                  variant="invisible"
                  disabled={busy}
                  onClick={() => {
                    setEdit(null)
                    setError('')
                  }}
                >
                  Cancel
                </Button>
              </span>
            </BuilderItem>
          ) : (
            <>
              <BuilderItem
                title={mandateHeadline(mandate)}
                actions={
                  <span className="tw:flex tw:gap-2">
                    <Button
                      variant="secondary"
                      size="small"
                      disabled={busy}
                      onClick={() => {
                        setEdit(editFormOf(mandate))
                        setError('')
                      }}
                    >
                      Edit
                    </Button>
                    <Button
                      variant="danger"
                      size="small"
                      disabled={busy}
                      onClick={() => setRevoking(true)}
                    >
                      Revoke…
                    </Button>
                  </span>
                }
              >
                <p className="tw:m-0 tw:text-sm">{mandate.task}</p>
                <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
                  {mandateExpiry(mandate)}
                </p>
                <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
                  Edit the budget, cap, expiry or task, or revoke it to stop all spending.
                </p>
                {paymentWindow(mandate) && (
                  <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
                    {paymentWindow(mandate)}
                  </p>
                )}
              </BuilderItem>
              {agent.owner && (
                <SpendersBlock
                  client={client}
                  mandate={mandate}
                  busy={busy}
                  onSave={saveSpenders}
                />
              )}
            </>
          )
        ) : (
          <>
            {!agent.owner && funding.data?.source === 'none' && (
              <Note tone="neutral">
                No budget pays for your runs of this agent yet. Set your own below, or ask the
                agent's owner to share theirs. Without one, a purchase is refused with{' '}
                <code>no_active_mandate</code>.
              </Note>
            )}
            {shared && useOwn && (
              <span>
                <Button
                  variant="secondary"
                  onClick={() => {
                    setUseOwn(false)
                    setError('')
                  }}
                >
                  Keep using {payer}'s budget
                </Button>
              </span>
            )}
            <BuilderItem title="Set a budget">
              <BudgetFields form={form} onChange={setForm} />
              <span>
                <Button variant="primary" disabled={busy} onClick={create}>
                  {busy ? 'Saving…' : 'Set budget'}
                </Button>
              </span>
            </BuilderItem>
          </>
        )}
        {errorNote}
        {agent.owner && <TokenBlock client={client} agent={agent} />}
      </>
    )
  }

  return (
    <BuilderSection
      {...chrome}
      title="Spending"
      note="what it may buy"
      summary={spendingSummary({ saved: true, loading, shared: paidByOwner, payer, mandate })}
    >
      <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
        {agent.owner
          ? 'A USD budget for paid services, paid from your own spending allowance.'
          : "What pays for your runs of this agent: your own USD budget, or the owner's if they shared it."}
      </p>
      {body()}
      <ConfirmAction
        open={revoking && !!mandate}
        title={mandate ? `Revoke the ${mandateHeadline(mandate)} budget?` : ''}
        body={
          agent.owner
            ? 'Every purchase this agent and its tokens make is refused from now on. A revoked budget cannot be turned back on; you would set a new one.'
            : 'Your runs of this agent can no longer buy anything. A revoked budget cannot be turned back on; you would set a new one.'
        }
        confirmLabel="Revoke budget"
        busy={busy}
        onCancel={() => setRevoking(false)}
        onConfirm={revoke}
      />
    </BuilderSection>
  )
}

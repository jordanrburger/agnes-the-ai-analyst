import { Button, FormGroup, Label, PasswordInput, TextInput } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useId, useState } from 'react'
import { humanError, placeErrors } from '../../api/errorMessages'
import {
  ActivityList,
  ConfirmAction,
  DebouncedSearchInput,
  QUICK_FILTER_THRESHOLD,
  StateView,
  matchesAllTerms,
  relativeAgo,
  type ActivityItem,
} from '../../patterns'
import { DialogShell } from '../../patterns/DialogShell'
import { computersApi, loginsKey, type ComputerLogin } from './api'
import { computerOrigin, type Computer } from './model'

const EMPTY = { origin: '', username: '', password: '' }

export function LoginsSection({ computer }: { computer: Computer }) {
  const client = useQueryClient()
  const siteId = useId()
  const userId = useId()
  const passwordId = useId()
  const [adding, setAdding] = useState(false)
  const [form, setForm] = useState(EMPTY)
  const [term, setTerm] = useState('')
  const [removing, setRemoving] = useState<ComputerLogin | null>(null)
  const logins = useQuery({
    queryKey: loginsKey(computer.id),
    queryFn: () => computersApi.logins(computer.id),
    retry: false,
  })
  useEffect(() => {
    if (adding) setForm(EMPTY)
  }, [adding])
  const add = useMutation({
    mutationFn: () =>
      computersApi.addLogin(computer.id, {
        origin: form.origin.trim(),
        username: form.username.trim(),
        password: form.password,
      }),
    meta: { success: 'Login saved', errorShownInline: true },
    onSuccess: () => {
      setAdding(false)
      setForm(EMPTY)
      void client.invalidateQueries({ queryKey: loginsKey(computer.id) })
    },
  })
  const remove = useMutation({
    mutationFn: (login: ComputerLogin) => computersApi.removeLogin(computer.id, login.id),
    meta: { success: 'Login removed' },
    onSuccess: () => {
      setRemoving(null)
      void client.invalidateQueries({ queryKey: loginsKey(computer.id) })
    },
    onError: () => setRemoving(null),
  })
  const close = () => {
    add.reset()
    setAdding(false)
  }
  const missing = !form.origin.trim()
    ? 'Enter the site first.'
    : !form.username.trim()
      ? 'Enter the username first.'
      : !form.password
        ? 'Enter the password first.'
        : undefined
  const server = placeErrors(add.error, {
    origin: ['invalid_origin'],
    username: ['invalid_username'],
    password: ['invalid_password'],
  })
  if (logins.isPending) return <StateView state="loading" message="Loading saved logins" />
  if (logins.isError)
    return (
      <StateView
        state="failed"
        message={`Could not load the saved logins. ${humanError(logins.error)}`}
        action={<Button onClick={() => void logins.refetch()}>Try again</Button>}
      />
    )
  const now = new Date()
  const shown = logins.data.filter((login) =>
    matchesAllTerms([login.origin, login.username, login.label], term),
  )
  const items = shown.map((login): ActivityItem => ({
    id: login.id,
    tone: 'ready',
    title: computerOrigin(login.origin),
    context: login.label ? `${login.username} · ${login.label}` : login.username,
    when: login.last_used_at ? relativeAgo(login.last_used_at, now) : 'Not used yet',
    actions: [{ label: 'Remove', tone: 'danger', onClick: () => setRemoving(login) }],
  }))
  return (
    <>
      <div>
        <Button variant="secondary" onClick={() => setAdding(true)}>
          Add a login
        </Button>
      </div>
      {logins.data.length === 0 ? (
        <StateView
          state="empty"
          message="No saved logins. Save one and an agent can sign in to that site without ever seeing the password."
        />
      ) : (
        <>
          {logins.data.length > QUICK_FILTER_THRESHOLD || term ? (
            <DebouncedSearchInput
              q={term}
              label="Search saved logins"
              placeholder="Search logins…"
              onCommit={(next) => setTerm(next.trim())}
            />
          ) : null}
          {shown.length === 0 ? (
            <StateView
              state="nothing_found"
              message="No login matches your search."
              action={
                <Button variant="secondary" onClick={() => setTerm('')}>
                  Clear search
                </Button>
              }
            />
          ) : (
            <ActivityList
              search={{ elsewhere: 'The search above the table filters every saved login.' }}
              label="Saved logins"
              layout="table"
              items={items}
              columns={['Site', '', 'Last used']}
            />
          )}
        </>
      )}
      <DialogShell
        open={adding}
        title="Add a login"
        body="The password goes to the vault. Agents ask for it to be typed into a page and never see it, and it is not shown again."
        initialFocusId={siteId}
        error={server.rest}
        onDismiss={close}
        dirty={form.origin !== '' || form.username !== '' || form.password !== ''}
        actions={
          <>
            <Button variant="invisible" onClick={close} disabled={add.isPending}>
              Cancel
            </Button>
            <Button
              variant="primary"
              disabled={add.isPending}
              disabledReason={missing}
              onClick={() => add.mutate()}
            >
              {add.isPending ? 'Saving…' : 'Save login'}
            </Button>
          </>
        }
      >
        <FormGroup state={server.at('origin') ? 'error' : 'default'}>
          <Label htmlFor={siteId}>Site</Label>
          <TextInput
            id={siteId}
            value={form.origin}
            maxLength={300}
            placeholder="app.example.com"
            onValueChange={(origin) => setForm((prev) => ({ ...prev, origin }))}
          />
          {server.at('origin') && (
            <FormGroup.Error role="alert">{server.at('origin')}</FormGroup.Error>
          )}
        </FormGroup>
        <FormGroup state={server.at('username') ? 'error' : 'default'}>
          <Label htmlFor={userId}>Username</Label>
          <TextInput
            id={userId}
            value={form.username}
            maxLength={200}
            autoComplete="off"
            onValueChange={(username) => setForm((prev) => ({ ...prev, username }))}
          />
          {server.at('username') && (
            <FormGroup.Error role="alert">{server.at('username')}</FormGroup.Error>
          )}
        </FormGroup>
        <FormGroup state={server.at('password') ? 'error' : 'default'}>
          <Label htmlFor={passwordId}>Password</Label>
          <PasswordInput
            id={passwordId}
            value={form.password}
            maxLength={1024}
            autoComplete="new-password"
            onValueChange={(password) => setForm((prev) => ({ ...prev, password }))}
          />
          {server.at('password') && (
            <FormGroup.Error role="alert">{server.at('password')}</FormGroup.Error>
          )}
        </FormGroup>
      </DialogShell>
      <ConfirmAction
        open={removing !== null}
        title={`Remove the login for ${removing ? computerOrigin(removing.origin) : 'this site'}?`}
        body="The password is deleted from the vault. Agents can no longer sign in to this site with it."
        confirmLabel="Remove"
        busyLabel="Removing…"
        busy={remove.isPending}
        tone="danger"
        onCancel={() => setRemoving(null)}
        onConfirm={() => removing && remove.mutate(removing)}
      />
    </>
  )
}

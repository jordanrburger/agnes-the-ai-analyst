import { Button, FormGroup, Label, TextInput } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useId, useState } from 'react'
import type { ApiClient } from '../../api/client'
import { ApiError } from '../../api/errors'
import { placeErrors } from '../../api/errorMessages'
import { DialogShell } from '../../patterns/DialogShell'
import type { PersonOption } from '../../patterns/PersonPicker'
import { AdminPersonPicker } from '../artifact-handover/AdminPersonPicker'
import { toast } from '../../patterns/toast'
import { PEOPLE_KEY } from '../people/api'
import { ADMIN_DIRECTORY_KEY, identityFailure } from './api'
import { DirectoryPersonPicker } from './DirectoryPersonPicker'
import { useBrand } from '../../brand'
import {
  addAlias,
  linkAccount,
  linkRecord,
  personRecord,
  removeAlias,
  unlinkAccount,
  unlinkRecord,
  type DirectoryPersonOut,
  type UnmatchedRecord,
} from './reviewApi'

function useRefresh() {
  const queryClient = useQueryClient()
  return () => {
    void queryClient.invalidateQueries({ queryKey: ADMIN_DIRECTORY_KEY })
    void queryClient.invalidateQueries({ queryKey: PEOPLE_KEY })
  }
}

export function LinkRecordDialog({
  record,
  onClose,
}: {
  record: UnmatchedRecord
  onClose: () => void
}) {
  const refresh = useRefresh()
  const id = useId()
  const [person, setPerson] = useState<PersonOption | null>(null)
  const [error, setError] = useState<string | undefined>()
  const link = useMutation({
    mutationFn: () => linkRecord(person?.email ?? '', record.id),
    meta: { success: { inPlace: true }, errorShownInline: true },
    onSuccess: () => {
      toast.success(`Linked ${record.email} to ${person?.email ?? ''}.`)
      refresh()
      onClose()
    },
    onError: (failure) => setError(identityFailure(failure)),
  })
  return (
    <DialogShell
      open
      title={`Link ${record.name || record.email}`}
      body="Pick the person this provider record is. Its id is bound to them from now on and a different email becomes an alias."
      initialFocusId={id}
      error={error}
      onDismiss={() => {
        if (!link.isPending) onClose()
      }}
      actions={
        <>
          <Button type="button" variant="invisible" disabled={link.isPending} onClick={onClose}>
            Cancel
          </Button>
          <Button
            type="button"
            disabled={link.isPending || person === null}
            disabledReason={
              !link.isPending && person === null ? 'Pick the person first' : undefined
            }
            isLoading={link.isPending}
            onClick={() => {
              setError(undefined)
              link.mutate()
            }}
          >
            Link
          </Button>
        </>
      }
    >
      <FormGroup>
        <Label htmlFor={id}>Person</Label>
        <DirectoryPersonPicker
          id={id}
          label="Person"
          value={person}
          onChange={setPerson}
          disabled={link.isPending}
        />
      </FormGroup>
    </DialogShell>
  )
}

function aliasHelpText(aliases: string[] | null, loading: boolean, failure: unknown): string {
  if (loading) return 'Loading the aliases on file…'
  if (failure instanceof ApiError && failure.status === 404)
    return 'This person has no directory record yet, so there are no aliases on file.'
  if (failure) return 'The aliases on file could not be loaded. Adding or removing one still works.'
  if (aliases === null) return 'Aliases already on file show here after you add or remove one.'
  return aliases.length === 0 ? 'This person has no aliases.' : 'Aliases on file:'
}

export function PersonDialog({
  api,
  person,
  userId,
  onClose,
}: {
  api: ApiClient
  person: string
  userId?: string | null
  onClose: () => void
}) {
  const brand = useBrand()
  const refresh = useRefresh()
  const aliasId = useId()
  const accountId = useId()
  const [current, setCurrent] = useState<DirectoryPersonOut | null>(null)
  const [alias, setAlias] = useState('')
  const [account, setAccount] = useState<PersonOption | null>(null)
  const [failure, setFailure] = useState<unknown>(null)
  const accepted = (answer: DirectoryPersonOut) => {
    setCurrent(answer)
    setFailure(null)
    refresh()
  }
  const failed = (error: unknown) => setFailure(error)
  const loaded = useQuery({
    queryKey: [...ADMIN_DIRECTORY_KEY, 'person', person],
    queryFn: () => personRecord(person),
    retry: false,
  })
  const known = current ?? loaded.data ?? null
  const placed = placeErrors(failure, {
    alias: ['directory_alias_taken', 'directory_alias_invalid'],
    account: ['directory_user_not_found', 'directory_user_already_linked'],
  })
  const aliasError = placed.at('alias') ? identityFailure(failure) : undefined
  const accountError = placed.at('account') ? identityFailure(failure) : undefined
  const add = useMutation({
    mutationFn: () => addAlias(person, alias.trim()),
    meta: { success: { inPlace: true }, errorShownInline: true },
    onSuccess: (answer) => {
      setAlias('')
      accepted(answer)
    },
    onError: failed,
  })
  const remove = useMutation({
    mutationFn: (email: string) => removeAlias(person, email),
    meta: { success: { inPlace: true }, errorShownInline: true },
    onSuccess: accepted,
    onError: failed,
  })
  const attach = useMutation({
    mutationFn: () => linkAccount(person, account?.id ?? ''),
    meta: { success: { inPlace: true }, errorShownInline: true },
    onSuccess: (answer) => {
      setAccount(null)
      accepted(answer)
    },
    onError: failed,
  })
  const detach = useMutation({
    mutationFn: () => unlinkAccount(person),
    meta: { success: { inPlace: true }, errorShownInline: true },
    onSuccess: accepted,
    onError: failed,
  })
  const detachRecord = useMutation({
    mutationFn: (recordId: string) => unlinkRecord(person, recordId),
    meta: { success: { inPlace: true }, errorShownInline: true },
    onSuccess: accepted,
    onError: failed,
  })
  const busy =
    add.isPending ||
    remove.isPending ||
    attach.isPending ||
    detach.isPending ||
    detachRecord.isPending
  const linkedUser = known ? known.user_id : (userId ?? null)
  const aliases = known?.aliases ?? null
  const aliasHelp = aliasHelpText(
    aliases,
    current === null && loaded.isPending,
    current === null ? loaded.error : null,
  )
  return (
    <DialogShell
      open
      size="large"
      title={`Aliases and account of ${person}`}
      body="An alias is another address that reaches this person: a former email or a second address a file or a provider uses."
      initialFocusId={aliasId}
      error={placed.rest ? identityFailure(failure) : undefined}
      onDismiss={() => {
        if (!busy) onClose()
      }}
      actions={
        <Button type="button" variant="secondary" disabled={busy} onClick={onClose}>
          Close
        </Button>
      }
    >
      <FormGroup state={aliasError ? 'error' : 'default'}>
        <Label htmlFor={aliasId}>Add an alias</Label>
        <div className="tw:flex tw:gap-2">
          <TextInput
            id={aliasId}
            value={alias}
            onValueChange={setAlias}
            placeholder="former.address@example.com"
          />
          <Button
            type="button"
            variant="secondary"
            disabled={busy || alias.trim() === ''}
            disabledReason={!busy && alias.trim() === '' ? 'Type the address first' : undefined}
            isLoading={add.isPending}
            onClick={() => add.mutate()}
          >
            Add
          </Button>
        </div>
        {aliasError && <FormGroup.Error role="alert">{aliasError}</FormGroup.Error>}
        <FormGroup.Help>{aliasHelp}</FormGroup.Help>
        {aliases !== null && aliases.length > 0 && (
          <ul className="tw:m-0 tw:flex tw:list-none tw:flex-col tw:gap-1 tw:p-0">
            {aliases.map((email) => (
              <li key={email} className="tw:flex tw:items-center tw:justify-between tw:gap-2">
                <span className="tw:min-w-0 tw:break-all tw:text-sm">{email}</span>
                <Button
                  type="button"
                  size="small"
                  variant="invisible"
                  aria-label={`Remove alias ${email}`}
                  disabled={busy}
                  onClick={() => remove.mutate(email)}
                >
                  Remove
                </Button>
              </li>
            ))}
          </ul>
        )}
      </FormGroup>
      <FormGroup state={accountError ? 'error' : 'default'}>
        <Label htmlFor={linkedUser ? undefined : accountId}>{`${brand.full} account`}</Label>
        {linkedUser ? (
          <div className="tw:flex tw:items-center tw:justify-between tw:gap-2">
            <span className="tw:min-w-0 tw:break-all tw:text-sm">{`Linked to account ${linkedUser}`}</span>
            <Button
              type="button"
              size="small"
              variant="secondary"
              disabled={busy}
              isLoading={detach.isPending}
              onClick={() => detach.mutate()}
            >
              Unlink account
            </Button>
          </div>
        ) : (
          <div className="tw:flex tw:gap-2">
            <div className="tw:min-w-0 tw:flex-1">
              <AdminPersonPicker
                api={api}
                id={accountId}
                label={`${brand.full} account`}
                placeholder="Search accounts by name or email"
                value={account}
                onChange={setAccount}
              />
            </div>
            <Button
              type="button"
              variant="secondary"
              disabled={busy || account === null}
              disabledReason={!busy && account === null ? 'Pick the account first' : undefined}
              isLoading={attach.isPending}
              onClick={() => attach.mutate()}
            >
              Link account
            </Button>
          </div>
        )}
        {accountError && <FormGroup.Error role="alert">{accountError}</FormGroup.Error>}
      </FormGroup>
      {known?.linked && known.linked.length > 0 && (
        <FormGroup>
          <Label>Linked provider records</Label>
          <ul className="tw:m-0 tw:flex tw:list-none tw:flex-col tw:gap-1 tw:p-0">
            {known.linked.map((record) => (
              <li key={record.id} className="tw:flex tw:items-center tw:justify-between tw:gap-2">
                <span className="tw:min-w-0 tw:break-all tw:text-sm">{`${record.email} · ${record.source}`}</span>
                <Button
                  type="button"
                  size="small"
                  variant="invisible"
                  aria-label={`Unlink ${record.email} from ${record.source}`}
                  disabled={busy}
                  onClick={() => detachRecord.mutate(record.id)}
                >
                  Unlink
                </Button>
              </li>
            ))}
          </ul>
        </FormGroup>
      )}
    </DialogShell>
  )
}

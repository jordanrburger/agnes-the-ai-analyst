import { Alert, Button, FormGroup, Label, TextInput } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useId, useState, type ReactNode } from 'react'
import {
  AppLink,
  ConfirmAction,
  CopyValue,
  obtainCancelled,
  FactList,
  SidePanel,
  SidePanelSection,
  StateView,
  Timestamp,
} from '../../patterns'
import { pluralize } from '../../patterns/pluralize'
import { toast } from '../../patterns/toast'
import { PEOPLE_KEY } from '../people/api'
import { ADMIN_DIRECTORY_KEY, directoryFailure } from './api'
import { scimApi, scimSourceKey } from './scimSources'
import { useBrand } from '../../brand'

const RANK_PATTERN = /^[1-9]\d{0,2}$/

function Body({ children }: { children: ReactNode }) {
  return <div className="tw:flex tw:flex-col tw:gap-3">{children}</div>
}

function when(value: string | null | undefined): ReactNode {
  return value ? <Timestamp value={value} /> : 'Never'
}

function RankEditor({ name, current }: { name: string; current: number | null | undefined }) {
  const ids = useId()
  const queryClient = useQueryClient()
  const [value, setValue] = useState(current === null || current === undefined ? '' : `${current}`)
  const [error, setError] = useState<string | undefined>()
  const save = useMutation({
    mutationFn: () => scimApi.setRank(name, Number(value.trim())),
    meta: { success: { inPlace: true }, errorShownInline: true },
    onSuccess: () => {
      toast.success('The rank is changed.')
      void queryClient.invalidateQueries({ queryKey: ADMIN_DIRECTORY_KEY })
      void queryClient.invalidateQueries({ queryKey: PEOPLE_KEY })
    },
    onError: (failure) => setError(directoryFailure(failure)),
  })
  const valid = RANK_PATTERN.test(value.trim())
  return (
    <Body>
      <FormGroup>
        <Label htmlFor={`${ids}-rank`}>Rank</Label>
        <TextInput
          id={`${ids}-rank`}
          autoComplete="off"
          inputMode="numeric"
          value={value}
          onValueChange={(next) => {
            setError(undefined)
            setValue(next)
          }}
        />
        <FormGroup.Help>
          Where this SCIM source stands in the source order: the first source that speaks for a
          field decides it.
        </FormGroup.Help>
      </FormGroup>
      <div>
        <Button
          type="button"
          variant="secondary"
          isLoading={save.isPending}
          disabled={save.isPending || !valid || value.trim() === `${current ?? ''}`}
          disabledReason={valid ? undefined : 'Enter the rank as a whole number from 1'}
          onClick={() => {
            setError(undefined)
            save.mutate()
          }}
        >
          Change rank
        </Button>
      </div>
      {error && <Alert variant="error">{error}</Alert>}
    </Body>
  )
}

export function ScimSourcePanel({
  name,
  onClose,
  onRemove,
}: {
  name: string
  onClose: () => void
  onRemove: (name: string, people: number) => void
}) {
  const brand = useBrand()
  const queryClient = useQueryClient()
  const [issuedUntil, setIssuedUntil] = useState<string | null>(null)
  const [confirming, setConfirming] = useState<{
    proceed: () => void
    cancel: () => void
  } | null>(null)
  const config = useQuery({ queryKey: scimSourceKey(name), queryFn: () => scimApi.get(name) })
  const data = config.data

  const issueToken = async (): Promise<string> => {
    const token = await scimApi.issueToken(name)
    setIssuedUntil(token.expires_at)
    void queryClient.invalidateQueries({ queryKey: ADMIN_DIRECTORY_KEY })
    void queryClient.invalidateQueries({ queryKey: PEOPLE_KEY })
    return token.token
  }
  const obtain = () =>
    new Promise<string>((resolve, reject) => {
      setConfirming({
        proceed: () => {
          setConfirming(null)
          issueToken().then(resolve, reject)
        },
        cancel: () => {
          setConfirming(null)
          reject(obtainCancelled())
        },
      })
    })

  return (
    <SidePanel
      open
      onOpenChange={(open) => !open && onClose()}
      title={name}
      subtitle="SCIM source"
      lockEscape={confirming !== null}
      footer={
        <>
          <Button type="button" variant="invisible" onClick={onClose}>
            Close
          </Button>
          <Button
            type="button"
            variant="danger"
            disabled={!data}
            disabledReason={data ? undefined : 'The SCIM source is still loading'}
            onClick={() => data && onRemove(name, data.row_count)}
          >
            Remove source
          </Button>
        </>
      }
    >
      <div className="tw:flex tw:flex-col tw:gap-6">
        {config.isPending && <StateView state="loading" message="Loading the SCIM source…" />}
        {config.isError && (
          <StateView
            state="failed"
            message={`The SCIM source did not load. ${directoryFailure(config.error)}`}
            action={
              <Button variant="secondary" onClick={() => void config.refetch()}>
                Try again
              </Button>
            }
          />
        )}
        {data && (
          <>
            <ConfirmAction
              open={confirming !== null}
              tone="primary"
              title="Issue a new token?"
              body="Any earlier token stops working at once. Your identity provider cannot provision people until you paste the new token into it."
              confirmLabel="Issue new token"
              busy={false}
              onCancel={() => confirming?.cancel()}
              onConfirm={() => confirming?.proceed()}
            />
            <SidePanelSection
              title="Connection"
              description="Your identity provider pushes people to this address."
            >
              <Body>
                <FactList
                  layout="properties"
                  wrapLabels
                  label="Connection"
                  facts={[
                    { label: 'Rank', value: data.rank ?? '—' },
                    { label: 'People', value: pluralize(data.row_count, 'person', 'people') },
                    {
                      label: 'Users pushed',
                      value: data.scim_users ? pluralize(data.scim_users, 'user') : 'None yet',
                    },
                    { label: 'Last push', value: when(data.last_event_at) },
                    ...(data.unmatched > 0
                      ? [
                          {
                            label: 'Unmatched',
                            value: (
                              <>
                                {pluralize(data.unmatched, 'person', 'people')} to link ·{' '}
                                <AppLink href="/admin/directory?tab=review#unmatched">
                                  Open Review
                                </AppLink>
                              </>
                            ),
                          },
                        ]
                      : []),
                  ]}
                />
                <CopyValue label="SCIM address" value={data.scim_endpoint} />
              </Body>
            </SidePanelSection>
            <SidePanelSection
              title="Order"
              description="The rank decides which source wins when two of them speak for the same field."
            >
              <RankEditor name={name} current={data.rank} />
            </SidePanelSection>
            <SidePanelSection
              title="Token"
              description="The bearer token your identity provider sends. It works at the SCIM address for this SCIM source only."
            >
              <Body>
                <Alert variant="warning">
                  The token is shown once. Copy it now and give it to your identity provider.
                  Issuing a new token revokes the earlier one, so the provider stops until you give
                  it the new one.
                </Alert>
                <CopyValue
                  label="Issue a new token and copy it"
                  pendingLabel="Issuing…"
                  copiedLabel="Token copied"
                  revealLabel="Show it once"
                  revealTitle="Copy the token now"
                  revealHint="Select it and copy it. It will not be shown again."
                  obtainFailedText="No new token was issued. Try again if you still want one."
                  obtain={obtain}
                />
                <p className="tw:m-0 tw:text-sm">
                  {issuedUntil ? (
                    <>
                      The new token expires <Timestamp value={issuedUntil} />.
                    </>
                  ) : (
                    `A token lasts 365 days. ${brand.full} does not show when an earlier token was issued or last used.`
                  )}
                </p>
              </Body>
            </SidePanelSection>
          </>
        )}
      </div>
    </SidePanel>
  )
}

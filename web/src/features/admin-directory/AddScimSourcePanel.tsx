import { Alert, FormGroup, Label, TextInput } from '@keboola/design'
import { useQueryClient } from '@tanstack/react-query'
import { useId, useState, type ReactNode } from 'react'
import { CopyValue, PanelSteps } from '../../patterns'
import { PEOPLE_KEY } from '../people/api'
import { ADMIN_DIRECTORY_KEY, directoryFailure } from './api'
import { scimApi } from './scimSources'

const NAME_PATTERN = /^[a-z][a-z0-9-]{0,39}$/
const RANK_PATTERN = /^[1-9]\d{0,2}$/
const NAME_RULE =
  'Name the SCIM source with 1 to 40 lowercase letters, digits or hyphens, starting with a letter.'
const RANK_RULE = 'Enter the rank as a whole number from 1, or leave it empty to go last.'

function Column({ children }: { children: ReactNode }) {
  return <div className="tw:flex tw:flex-col tw:gap-3 tw:pt-3">{children}</div>
}

export function AddScimSourcePanel({
  open,
  onOpenChange,
}: {
  open: boolean
  onOpenChange: (open: boolean) => void
}) {
  const queryClient = useQueryClient()
  const ids = useId()
  const [name, setName] = useState('scim')
  const [rank, setRank] = useState('')
  const [created, setCreated] = useState<string | null>(null)
  const [endpoint, setEndpoint] = useState<string | null>(null)

  const refresh = () => {
    void queryClient.invalidateQueries({ queryKey: ADMIN_DIRECTORY_KEY })
    void queryClient.invalidateQueries({ queryKey: PEOPLE_KEY })
  }

  const add = async (): Promise<string | null> => {
    if (created !== null) return null
    const clean = name.trim()
    if (!NAME_PATTERN.test(clean)) return NAME_RULE
    if (rank.trim() !== '' && !RANK_PATTERN.test(rank.trim())) return RANK_RULE
    try {
      const config = await scimApi.create({
        name: clean,
        kind: 'scim',
        ...(rank.trim() !== '' && { rank: Number(rank.trim()) }),
      })
      setCreated(clean)
      setEndpoint(config.scim_endpoint)
      refresh()
      return null
    } catch (failure) {
      return directoryFailure(failure)
    }
  }

  const issueToken = async (): Promise<string> => {
    const issued = await scimApi.issueToken(created ?? name.trim())
    setEndpoint(issued.scim_endpoint)
    return issued.token
  }

  const source = (
    <>
      <FormGroup>
        <Label htmlFor={`${ids}-name`}>Name</Label>
        <TextInput
          id={`${ids}-name`}
          autoComplete="off"
          value={name}
          disabled={created !== null}
          onValueChange={setName}
        />
        <FormGroup.Help>
          How the SCIM source is named in the source order. Lowercase letters, digits and hyphens.
        </FormGroup.Help>
      </FormGroup>
      <FormGroup>
        <Label htmlFor={`${ids}-rank`}>Rank (optional)</Label>
        <TextInput
          id={`${ids}-rank`}
          autoComplete="off"
          inputMode="numeric"
          value={rank}
          disabled={created !== null}
          onValueChange={setRank}
        />
        <FormGroup.Help>
          Where the SCIM source stands in the source order. Leave it empty to go last.
        </FormGroup.Help>
      </FormGroup>
      <Alert variant="info">
        A SCIM source never provisions groups. A person your identity provider deactivates is marked
        as having left; deleting one removes them from this SCIM source only.
      </Alert>
    </>
  )

  const tokenStep = (
    <Column>
      <p>
        Give your identity provider the SCIM address and a token. The token works for this SCIM
        source only; issuing another one later replaces it.
      </p>
      {endpoint && <CopyValue label="SCIM address" value={endpoint} />}
      <Alert variant="warning">
        The token is shown once. It goes to your clipboard when you issue it: paste it into your
        identity provider before you leave this step.
      </Alert>
      <CopyValue
        label="Issue a token and copy it"
        pendingLabel="Issuing…"
        copiedLabel="Token copied"
        revealLabel="Show it once"
        revealTitle="Copy the token now"
        revealHint="Select it and copy it. It will not be shown again."
        obtainFailedText="The token could not be issued. Try again."
        obtain={issueToken}
      />
    </Column>
  )

  return (
    <PanelSteps
      open={open}
      onOpenChange={onOpenChange}
      title="Add a SCIM source"
      subtitle="Your identity provider pushes people here. You give it an address and a one-time token."
      label="SCIM source steps"
      dirty={created === null && (name !== 'scim' || rank !== '')}
      steps={[
        {
          label: 'SCIM source',
          body: source,
          validate: add,
          submitLabel: 'Add the SCIM source',
          busyLabel: 'Adding…',
        },
        { label: 'Token', body: tokenStep },
      ]}
      finishLabel="Done"
      busyLabel="Finishing…"
      onFinish={() => {
        refresh()
        return null
      }}
    />
  )
}

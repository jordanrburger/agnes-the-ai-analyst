import { Button, FormGroup, Label, TextInput } from '@keboola/design'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useEffect, useId, useState } from 'react'
import { humanError } from '../../api/errorMessages'
import {
  ActivityList,
  DebouncedSearchInput,
  QUICK_FILTER_THRESHOLD,
  StateView,
  matchesAllTerms,
  type ActivityItem,
} from '../../patterns'
import { DialogShell } from '../../patterns/DialogShell'
import { COMPUTERS_KEY, computerKey, computersApi } from './api'
import type { Computer } from './model'

export function SitesSection({
  computer,
  prefill,
  onPrefillDone,
}: {
  computer: Computer
  prefill?: string
  onPrefillDone?: () => void
}) {
  const client = useQueryClient()
  const inputId = useId()
  const [adding, setAdding] = useState(false)
  const [site, setSite] = useState('')
  const [fromLink, setFromLink] = useState(false)
  const sites = computer.allowed_sites ?? []
  useEffect(() => {
    if (!prefill) return
    setSite(prefill)
    setFromLink(true)
    setAdding(true)
  }, [prefill])
  const close = () => {
    setAdding(false)
    if (fromLink) onPrefillDone?.()
  }
  const save = useMutation({
    mutationFn: (next: string[]) => computersApi.setSites(computer.id, next),
    meta: { success: 'Allowed sites saved', errorShownInline: true },
    onSuccess: (fresh) => {
      close()
      client.setQueryData(computerKey(fresh.id), fresh)
      void client.invalidateQueries({ queryKey: COMPUTERS_KEY })
    },
  })
  const drop = useMutation({
    mutationFn: (next: string[]) => computersApi.setSites(computer.id, next),
    meta: { success: 'Allowed sites saved' },
    onSuccess: (fresh) => {
      client.setQueryData(computerKey(fresh.id), fresh)
      void client.invalidateQueries({ queryKey: COMPUTERS_KEY })
    },
  })
  const busy = save.isPending || drop.isPending
  const [term, setTerm] = useState('')
  const typed = site.trim()
  const shown = sites.filter((origin) => matchesAllTerms(origin, term))
  const items = shown.map((origin): ActivityItem => ({
    id: origin,
    tone: 'ready',
    title: origin,
    actions: [
      {
        label: 'Remove',
        tone: 'danger',
        disabled: busy,
        onClick: () => drop.mutate(sites.filter((other) => other !== origin)),
      },
    ],
  }))
  return (
    <>
      <div>
        <Button
          variant="secondary"
          disabled={drop.isPending}
          disabledReason={drop.isPending ? 'Saving the list…' : undefined}
          onClick={() => {
            setSite('')
            setFromLink(false)
            setAdding(true)
          }}
        >
          Add a site
        </Button>
      </div>
      {sites.length === 0 ? (
        <StateView
          state="empty"
          message="Any site. Add sites to limit the browser to them; the change applies to conversations that start afterwards."
        />
      ) : (
        <>
          {sites.length > QUICK_FILTER_THRESHOLD || term ? (
            <DebouncedSearchInput
              q={term}
              label="Search allowed sites"
              placeholder="Search sites…"
              onCommit={(next) => setTerm(next.trim())}
            />
          ) : null}
          {shown.length === 0 ? (
            <StateView
              state="nothing_found"
              message="No site matches your search."
              action={
                <Button variant="secondary" onClick={() => setTerm('')}>
                  Clear search
                </Button>
              }
            />
          ) : (
            <ActivityList
              search={{ elsewhere: 'The search above the table filters every allowed site.' }}
              label="Allowed sites"
              layout="table"
              items={items}
              columns={['Site', '', '']}
            />
          )}
        </>
      )}
      <DialogShell
        open={adding}
        title="Add an allowed site"
        body={
          fromLink
            ? "An agent's browser on this computer was refused this site. Add it and conversations that start from now on can open it."
            : 'The browser may open this site and no other once the list is not empty.'
        }
        initialFocusId={inputId}
        error={save.error ? humanError(save.error) : undefined}
        onDismiss={() => {
          save.reset()
          close()
        }}
        dirty={typed.length > 0 && !fromLink}
        actions={
          <>
            <Button
              variant="invisible"
              onClick={() => {
                save.reset()
                close()
              }}
              disabled={save.isPending}
            >
              Cancel
            </Button>
            <Button
              variant="primary"
              disabled={busy}
              disabledReason={typed ? undefined : 'Enter a site first.'}
              onClick={() => save.mutate([...sites, typed])}
            >
              {save.isPending ? 'Saving…' : 'Add site'}
            </Button>
          </>
        }
      >
        <FormGroup>
          <Label htmlFor={inputId}>Site</Label>
          <TextInput
            id={inputId}
            value={site}
            maxLength={300}
            placeholder="app.example.com"
            onValueChange={setSite}
          />
        </FormGroup>
      </DialogShell>
    </>
  )
}

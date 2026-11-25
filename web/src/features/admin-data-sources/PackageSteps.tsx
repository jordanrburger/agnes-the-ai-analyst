import { Button, FormGroup, Label, Select, TextInput } from '@keboola/design'
import { useState } from 'react'
import {
  AppLink,
  EditableRows,
  FactList,
  Note,
  SidePanelSection,
  StateView,
  type EditableChoice,
  type EditableColumn,
} from '../../patterns'
import { SHARING_LABEL, sharingLabel } from '../../patterns/sharing'
import { GroupPicker } from '../data-package-builder/GroupPicker'
import {
  LEAVE_OUT,
  existingValue,
  trayValue,
  type Board,
  type Bundled,
  type BundledPackage,
  type FailedGrant,
  type BundleTable,
  type Shares,
  type Tray,
} from './bundle'
import { useKeyedRows } from './keyedRows'
import type { Group, PackageOption } from './types'
import { pluralWord, pluralize } from '../../patterns/pluralize'

export type Seed = 'one' | 'bucket' | 'none'

interface Listing<T> {
  data: T | undefined
  isPending: boolean
  isError: boolean
}

const UNNAMED = 'Unnamed package'
const tablesText = (n: number) => pluralize(n, 'table')

export interface BundleBodyProps {
  board: Board
  version: number
  trays: readonly Tray[]
  assign: Readonly<Record<string, string>>
  labels: ReadonlyMap<string, string>
  packages: Listing<PackageOption[]>
  committed: ReadonlySet<string>
  existingChoice: string
  newTrayKey: () => string
  onSeed: (seed: Seed) => void
  onSeedExisting: (id: string) => void
  onTrays: (trays: Tray[]) => void
  onAssign: (assign: Record<string, string>) => void
}

export function BundleBody({
  board,
  version,
  trays,
  assign,
  labels,
  packages,
  committed,
  existingChoice,
  newTrayKey,
  onSeed,
  onSeedExisting,
  onTrays,
  onAssign,
}: BundleBodyProps) {
  const existing = packages.data ?? []
  const trayRows = useKeyedRows(trays, (t) => t.key)
  const counts = new Map<string, number>()
  for (const value of Object.values(assign)) counts.set(value, (counts.get(value) ?? 0) + 1)

  const trayColumns: EditableColumn[] = [
    { id: 'name', kind: 'text', header: 'Name', placeholder: 'Name the package' },
  ]
  const options = (): readonly EditableChoice[] => [
    { value: LEAVE_OUT, label: 'Leave out' },
    ...trays.map((t) => ({ value: trayValue(t.key), label: t.name.trim() || UNNAMED })),
    ...existing.map((p) => ({ value: existingValue(p.id), label: `${p.name} (existing)` })),
  ]
  const tableColumns: EditableColumn[] = [
    { id: 'package', kind: 'select', header: 'Package', options, placeholder: 'Leave out' },
  ]

  return (
    <>
      <p>
        Arrange the tables into data packages, the bundles analysts add to their workspace. Tables
        reach people only through a package. Nothing is final: merge, split or rename any time from{' '}
        <AppLink href="/admin/data-packages">Data packages</AppLink>.
      </p>
      <SidePanelSection title="Start from" description="Rearranges every table below.">
        <div className="tw:flex tw:flex-wrap tw:gap-2">
          <Button type="button" variant="secondary" size="small" onClick={() => onSeed('one')}>
            One package
          </Button>
          <Button type="button" variant="secondary" size="small" onClick={() => onSeed('bucket')}>
            One per bucket
          </Button>
          <Button type="button" variant="secondary" size="small" onClick={() => onSeed('none')}>
            Leave all out
          </Button>
        </div>
        {packages.isPending ? (
          <StateView state="loading" message="Loading data packages…" />
        ) : packages.isError ? (
          <Note tone="warn">
            Could not load the existing data packages, so adding tables to one is not offered right
            now.
          </Note>
        ) : existing.length > 0 ? (
          <FormGroup>
            <Label htmlFor="ds-bundle-existing">Or put every table into an existing package</Label>
            <Select
              id="ds-bundle-existing"
              placeholder="Choose a package"
              items={existing.map((p) => ({ value: p.id, label: p.name }))}
              value={existingChoice}
              onValueChange={(id) => id && onSeedExisting(String(id))}
            />
          </FormGroup>
        ) : null}
      </SidePanelSection>
      <SidePanelSection title="New packages">
        <EditableRows<Tray>
          key={`trays-${version}`}
          label="New packages"
          rows={trayRows}
          rowKey={(t) => t.key}
          rowLabel={(t) => t.name || UNNAMED}
          describe={{
            header: 'Tables',
            cell: (t) =>
              committed.has(t.key)
                ? `${tablesText(counts.get(trayValue(t.key)) ?? 0)} · created`
                : tablesText(counts.get(trayValue(t.key)) ?? 0),
          }}
          columns={trayColumns}
          initial={(t) => ({ name: trays.find((x) => x.key === t.key)?.name ?? t.name })}
          add={{ label: 'New package', create: () => ({ key: newTrayKey(), name: '' }) }}
          removable
          empty="No new packages. Start from One package or One per bucket, or add one."
          onChange={(entries) =>
            onTrays(entries.map(({ row, values }) => ({ key: row.key, name: values.name ?? '' })))
          }
        />
      </SidePanelSection>
      <SidePanelSection title="Tables" description="Pick the package each table goes into.">
        <EditableRows<BundleTable>
          key={`tables-${version}`}
          label="Tables to bundle"
          rows={board.tables}
          rowKey={(t) => t.id}
          rowLabel={(t) => labels.get(t.id) ?? t.id}
          describe={{ header: 'Table', cell: (t) => labels.get(t.id) ?? t.id }}
          columns={tableColumns}
          initial={(t) => ({ package: assign[t.id] ?? LEAVE_OUT })}
          onChange={(entries) =>
            onAssign(
              Object.fromEntries(
                entries.map(({ row, values }) => [row.id, values.package || LEAVE_OUT]),
              ),
            )
          }
        />
      </SidePanelSection>
    </>
  )
}

export interface ShareBodyProps {
  bundled: Bundled | null
  groups: Listing<Group[]>
  shares: Shares
  onShares: (shares: Shares) => void
  onCreateGroup: (name: string) => Promise<string | null>
}

interface NewGroupProps {
  onCreate: (name: string) => Promise<string | null>
  ticksFor: string | null
}

function AddedNote({ added }: { added: readonly BundledPackage[] }) {
  if (added.length === 0) return null
  return (
    <Note tone="neutral">
      {`Added ${added.map((p) => `${tablesText(p.tables)} to “${p.name}”`).join(', ')}. ${pluralWord(added.length, 'Its sharing is', 'Their sharing is')} unchanged.`}
    </Note>
  )
}

function NewGroup({ onCreate, ticksFor }: NewGroupProps) {
  const [name, setName] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [made, setMade] = useState<string | null>(null)
  const create = async () => {
    if (!name.trim()) {
      setError('Name the group first.')
      return
    }
    setBusy(true)
    setError(null)
    setMade(null)
    const failed = await onCreate(name.trim())
    setBusy(false)
    if (failed) setError(failed)
    else {
      setMade(name.trim())
      setName('')
    }
  }
  return (
    <SidePanelSection
      title="New group"
      description="Create a group to share with. Add its members in Access."
    >
      <FormGroup>
        <Label htmlFor="ds-share-new-group">Group name</Label>
        <TextInput
          id="ds-share-new-group"
          value={name}
          onValueChange={setName}
          placeholder="e.g. Finance"
          autoComplete="off"
        />
      </FormGroup>
      <div>
        <Button
          type="button"
          variant="secondary"
          size="small"
          disabled={busy}
          onClick={() => void create()}
        >
          {busy ? 'Creating…' : 'Create group'}
        </Button>
      </div>
      {error && <Note tone="danger">{error}</Note>}
      {made && (
        <Note tone="neutral">
          {ticksFor
            ? `“${made}” is created and ticked for “${ticksFor}”.`
            : `“${made}” is created. Tick it above for the packages it should get.`}
        </Note>
      )}
    </SidePanelSection>
  )
}

export function ShareBody({ bundled, groups, shares, onShares, onCreateGroup }: ShareBodyProps) {
  const created = bundled?.created ?? []
  if (created.length === 0)
    return (
      <>
        <AddedNote added={bundled?.added ?? []} />
        <Note tone="neutral">
          No new package was created, so there is nothing to share here. Share packages any time
          from <AppLink href="/admin/data-packages">Data packages</AppLink>.
        </Note>
      </>
    )
  return (
    <>
      <p>
        Who gets these packages? Optional lets a group add the package to their workspace; Automatic
        adds it for everyone in the group. Skip this and the packages stay{' '}
        {SHARING_LABEL.private.toLowerCase()}, so nobody can pull them yet.
      </p>
      <AddedNote added={bundled?.added ?? []} />
      {groups.isPending ? (
        <StateView state="loading" message="Loading groups…" />
      ) : groups.isError ? (
        <Note tone="danger">Could not load the groups. Close and share from Data packages.</Note>
      ) : (
        created.map((pkg) => (
          <SidePanelSection key={pkg.id} title={pkg.name} description={tablesText(pkg.tables)}>
            <GroupPicker
              groups={groups.data ?? []}
              chosen={shares[pkg.id] ?? {}}
              disabled={false}
              onChange={(chosen) => onShares({ ...shares, [pkg.id]: chosen })}
            />
          </SidePanelSection>
        ))
      )}
      {!groups.isPending && !groups.isError && (
        <NewGroup
          onCreate={onCreateGroup}
          ticksFor={created.length === 1 ? (created[0]?.name ?? null) : null}
        />
      )}
    </>
  )
}

export interface PackagesOutcomeProps {
  bundled: Bundled
  shares: Shares
  groups: readonly Group[]
  shareErrors: readonly FailedGrant[]
}

export function PackagesOutcome({ bundled, shares, groups, shareErrors }: PackagesOutcomeProps) {
  const groupName = (id: string) => {
    const group = groups.find((g) => g.id === id)
    return group ? group.display_name || group.name : id
  }
  const sharing = (pkg: BundledPackage) => {
    const names = Object.keys(shares[pkg.id] ?? {})
      .filter((id) => !shareErrors.some((f) => f.pkg === pkg.id && f.group === id))
      .map(groupName)
    return sharingLabel(names.length > 0 ? 'groups' : 'private', { names })
  }
  const packageName = (id: string) => bundled.created.find((p) => p.id === id)?.name ?? id
  const failed = [...bundled.created, ...bundled.added].flatMap((p) => p.failed)
  const facts = [
    ...bundled.created.map((p) => ({
      key: p.id,
      label: p.name,
      value: `${tablesText(p.tables)} · ${sharing(p)}`,
    })),
    ...bundled.added.map((p) => ({
      key: p.id,
      label: p.name,
      value: `${tablesText(p.tables)} added · sharing unchanged`,
    })),
  ]
  return (
    <>
      {facts.length > 0 && <FactList label="Data packages" facts={facts} />}
      {failed.length > 0 && (
        <Note tone="warn">{`Some tables could not be added to a package: ${failed.join(' · ')}`}</Note>
      )}
      {shareErrors.length > 0 && (
        <Note tone="warn">{`Some groups could not be given access: ${shareErrors.map((f) => `${groupName(f.group)} on “${packageName(f.pkg)}” (${f.error})`).join(' · ')}. Share again from Data packages.`}</Note>
      )}
      {bundled.leftOut > 0 && (
        <p>
          {`${tablesText(bundled.leftOut)} ${pluralWord(bundled.leftOut, 'is', 'are')} in no package, so nobody gets ${pluralWord(bundled.leftOut, 'it', 'them')} yet.`}
        </p>
      )}
    </>
  )
}

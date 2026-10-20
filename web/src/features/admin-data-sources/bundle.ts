import { ApiError } from '../../api/errors'
import type { PackageOption, Requirement } from './types'

export interface BundleTable {
  id: string
  bucket: string
}

export interface Tray {
  key: string
  name: string
}

export interface Board {
  trays: Tray[]
  tables: BundleTable[]
  assign: Record<string, string>
}

export const LEAVE_OUT = 'out'
export const trayValue = (key: string) => `tray:${key}`
export const existingValue = (id: string) => `pkg:${id}`

export function bucketPackageName(bucket: string): string {
  const last = bucket.split('.').pop() ?? ''
  const words = last
    .replace(/^c-/, '')
    .replace(/[-_]+/g, ' ')
    .trim()
    .split(/\s+/)
    .filter(Boolean)
    .map((w) => w.charAt(0).toUpperCase() + w.slice(1))
  return words.join(' ') || 'Package'
}

export function slugify(name: string): string {
  return (
    name
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, '-')
      .replace(/^-+|-+$/g, '') || 'package'
  )
}

const leftOut = (tables: readonly BundleTable[]) =>
  Object.fromEntries(tables.map((t) => [t.id, LEAVE_OUT]))

export function seedNone(tables: readonly BundleTable[]): Board {
  return { trays: [], tables: [...tables], assign: leftOut(tables) }
}

export function seedOne(tables: readonly BundleTable[], name: string, key: string): Board {
  return {
    trays: [{ key, name }],
    tables: [...tables],
    assign: Object.fromEntries(tables.map((t) => [t.id, trayValue(key)])),
  }
}

export function seedByBucket(tables: readonly BundleTable[], key: (n: number) => string): Board {
  const trays: Tray[] = []
  const byBucket = new Map<string, string>()
  const assign: Record<string, string> = {}
  for (const table of tables) {
    let tray = byBucket.get(table.bucket)
    if (!tray) {
      tray = key(trays.length)
      byBucket.set(table.bucket, tray)
      trays.push({ key: tray, name: bucketPackageName(table.bucket) })
    }
    assign[table.id] = trayValue(tray)
  }
  return { trays, tables: [...tables], assign }
}

export function seedExisting(tables: readonly BundleTable[], trays: Tray[], id: string): Board {
  return {
    trays,
    tables: [...tables],
    assign: Object.fromEntries(tables.map((t) => [t.id, existingValue(id)])),
  }
}

export interface PlannedTray extends Tray {
  tables: string[]
}

export interface Plan {
  trays: PlannedTray[]
  existing: { id: string; tables: string[] }[]
  leftOut: number
}

export function planOf(
  trays: readonly Tray[],
  tables: readonly BundleTable[],
  assign: Readonly<Record<string, string>>,
): Plan {
  const planned = trays.map((t) => ({ ...t, tables: [] as string[] }))
  const existing = new Map<string, string[]>()
  let out = 0
  for (const table of tables) {
    const target = assign[table.id] ?? LEAVE_OUT
    const tray = planned.find((t) => trayValue(t.key) === target)
    if (tray) tray.tables.push(table.id)
    else if (target.startsWith('pkg:')) {
      const id = target.slice('pkg:'.length)
      existing.set(id, [...(existing.get(id) ?? []), table.id])
    } else out += 1
  }
  return {
    trays: planned.filter((t) => t.tables.length > 0),
    existing: [...existing].map(([id, ids]) => ({ id, tables: ids })),
    leftOut: out,
  }
}

export function unnamedProblem(plan: Plan): string | null {
  const unnamed = plan.trays.filter((t) => !t.name.trim()).length
  if (unnamed === 0) return null
  return unnamed === 1
    ? 'Name the new package before creating it.'
    : `${unnamed} new packages still need a name.`
}

export interface BundledPackage {
  id: string
  name: string
  tables: number
  failed: string[]
}

export interface Bundled {
  created: BundledPackage[]
  added: BundledPackage[]
  leftOut: number
}

export interface BundleClient {
  createPackage: (name: string, slug: string) => Promise<string>
  addTable: (pkg: string, table: string) => Promise<unknown>
}

const detailOf = (error: unknown) => (error instanceof Error ? error.message : String(error))

async function attach(client: BundleClient, pkg: string, tables: readonly string[]) {
  const failed: string[] = []
  for (const table of tables)
    await client.addTable(pkg, table).catch((error: unknown) => {
      failed.push(`${table}: ${detailOf(error)}`)
    })
  return failed
}

async function create(client: BundleClient, name: string): Promise<string> {
  const slug = slugify(name)
  try {
    return await client.createPackage(name, slug)
  } catch (error) {
    if (!(error instanceof ApiError && error.status === 409)) throw error
    return client.createPackage(name, `${slug}-${Date.now() % 10000}`)
  }
}

export interface CommitResult {
  bundled: Bundled
  error: string | null
}

export async function commitBundle(
  client: BundleClient,
  plan: Plan,
  packages: readonly PackageOption[],
  committed: Map<string, { id: string; name: string }>,
): Promise<CommitResult> {
  const bundled: Bundled = { created: [], added: [], leftOut: plan.leftOut }
  for (const tray of plan.trays) {
    let made = committed.get(tray.key)
    if (!made) {
      const name = tray.name.trim()
      if (packages.some((p) => p.name.trim().toLowerCase() === name.toLowerCase()))
        return {
          bundled,
          error: `A data package named “${name}” already exists. Choose it from the existing packages, or give the new one another name.`,
        }
      try {
        made = { id: await create(client, name), name }
      } catch (error) {
        return {
          bundled,
          error: `Could not create “${name}”: ${detailOf(error)}. The packages before it are created; fix it and continue again.`,
        }
      }
      committed.set(tray.key, made)
    }
    const failed = await attach(client, made.id, tray.tables)
    bundled.created.push({ ...made, tables: tray.tables.length - failed.length, failed })
  }
  for (const target of plan.existing) {
    const failed = await attach(client, target.id, target.tables)
    const name = packages.find((p) => p.id === target.id)?.name ?? target.id
    bundled.added.push({
      id: target.id,
      name,
      tables: target.tables.length - failed.length,
      failed,
    })
  }
  return { bundled, error: null }
}

export type Shares = Record<string, Record<string, Requirement>>

export interface FailedGrant {
  pkg: string
  group: string
  error: string
}

export interface GrantClient {
  grant: (pkg: string, group: string, requirement: Requirement) => Promise<unknown>
}

export async function writeGrants(
  client: GrantClient,
  created: readonly BundledPackage[],
  shares: Shares,
): Promise<FailedGrant[]> {
  const failed: FailedGrant[] = []
  for (const pkg of created)
    for (const [group, requirement] of Object.entries(shares[pkg.id] ?? {}))
      await client.grant(pkg.id, group, requirement).catch((error: unknown) => {
        if (error instanceof ApiError && error.status === 409) return
        failed.push({ pkg: pkg.id, group, error: detailOf(error) })
      })
  return failed
}

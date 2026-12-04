import { ApiError } from '../../api/errors'
import { currentBrand } from '../../brand'
import type { AdminDataSourcesClient } from './api'

export interface KeboolaForm {
  name: string
  stackUrl: string
  token: string
  semantic: boolean
  masterToken: string
}

export const EMPTY_KEBOOLA_FORM: KeboolaForm = {
  name: '',
  stackUrl: '',
  token: '',
  semantic: false,
  masterToken: '',
}

export interface Connected {
  id: string
  name: string
  detectedName?: string
  semanticNote?: { tone: 'neutral' | 'warn'; text: string }
}

export class ConnectError extends Error {
  constructor(
    message: string,
    readonly raw: string,
    readonly connectionId?: string,
  ) {
    super(message)
    this.name = 'ConnectError'
  }
}

const plainCauses = (brand: string): [RegExp, string][] => [
  [
    /tokenInvalid|Invalid access token|401|unauthor/i,
    'That token was rejected. Check you copied a Storage API token for the right project — not an expired one, and not a token for a different stack.',
  ],
  [
    /403|forbidden|permission/i,
    `That token was accepted but is not allowed to read this project. It likely lacks the permissions ${brand} needs, or belongs to another project.`,
  ],
  [
    /ENOTFOUND|getaddrinfo|Name or service not known|could not resolve/i,
    'That host could not be found. Check the connection URL.',
  ],
  [
    /timeout|timed out|ETIMEDOUT/i,
    'The connection timed out. The host may be unreachable from this instance.',
  ],
  [
    /50\d|internal server error|bad gateway/i,
    'The upstream service returned an error. This is usually temporary — try again shortly.',
  ],
]

export function plainCause(detail: string): string {
  return (
    plainCauses(currentBrand().full).find(([re]) => re.test(detail))?.[1] ??
    'The connection could not be verified.'
  )
}

const detailOf = (error: unknown) => (error instanceof Error ? error.message : String(error))

export function normalizeStackUrl(raw: string): string {
  return raw.trim().replace(/\/+$/, '')
}

export function checkKeboolaForm(form: KeboolaForm): string | null {
  if (!/^https:\/\/\S+$/i.test(normalizeStackUrl(form.stackUrl)))
    return 'Enter a valid connection URL (starts with https://).'
  if (!form.token.trim()) return 'Paste a storage API token to validate the connection.'
  return null
}

async function saveRow(
  client: AdminDataSourcesClient,
  form: KeboolaForm,
  reuseId: string | null,
): Promise<string> {
  const name = form.name.trim()
  const stackUrl = normalizeStackUrl(form.stackUrl)
  if (reuseId) {
    const exists = await client.connection(reuseId).then(
      () => true,
      () => false,
    )
    if (exists) {
      try {
        await client.updateConnection(reuseId, {
          config: { stack_url: stackUrl },
          ...(name ? { name } : {}),
        })
      } catch (error) {
        throw new ConnectError(
          `Failed to update the connection URL: ${detailOf(error)}`,
          '',
          reuseId,
        )
      }
      return reuseId
    }
  }
  try {
    const row = await client.createConnection(name || `Untitled project ${Date.now()}`, stackUrl)
    return row.id
  } catch (error) {
    if (error instanceof ApiError && error.status === 409)
      throw new ConnectError(
        'A connection with this name already exists — pick a different name.',
        '',
      )
    throw new ConnectError(`Failed to create connection: ${detailOf(error)}`, '')
  }
}

async function enableSemantic(
  client: AdminDataSourcesClient,
  id: string,
  form: KeboolaForm,
): Promise<Connected['semanticNote']> {
  if (!form.semantic) return undefined
  const master = form.masterToken.trim()
  if (!master)
    return {
      tone: 'warn',
      text: 'Semantic layer skipped — no semantic-layer token was entered. Add one later on the source.',
    }
  try {
    await client.storeSecret(id, master, 'master')
    return {
      tone: 'neutral',
      text: 'Semantic layer enabled — business metrics and the glossary sync with the tables.',
    }
  } catch (error) {
    return {
      tone: 'warn',
      text: `Semantic-layer token was refused (${detailOf(error)}) — tables still work; add the token later on the source.`,
    }
  }
}

export async function connectKeboola(
  client: AdminDataSourcesClient,
  form: KeboolaForm,
  reuseId: string | null,
): Promise<Connected> {
  const id = await saveRow(client, form, reuseId)
  try {
    await client.storeSecret(id, form.token.trim(), 'storage')
  } catch (error) {
    const raw = detailOf(error)
    throw new ConnectError(plainCause(raw), raw, id)
  }
  const test = await client.testConnection(id).catch((error: unknown) => ({
    ok: false,
    error: detailOf(error),
    project_name: undefined,
    detail: undefined,
  }))
  if (!test.ok) {
    const raw = test.error ?? test.detail ?? ''
    throw new ConnectError(plainCause(raw), raw, id)
  }
  const typed = form.name.trim()
  const detected = test.project_name ?? undefined
  let name = typed
  if (!typed && detected) {
    name = await client.updateConnection(id, { name: detected }).then(
      () => detected,
      () => '',
    )
  }
  if (!name) name = (await client.connection(id)).name
  const semanticNote = await enableSemantic(client, id, form)
  return {
    id,
    name,
    ...(detected && detected !== name ? { detectedName: detected } : {}),
    ...(semanticNote ? { semanticNote } : {}),
  }
}

import { ApiError } from '../../api/errors'
import type { ApplyResult } from './draft'

export interface SaveMessage {
  tone: 'warn' | 'neutral'
  text: string
  errors?: string[]
  link?: { label: string; href: string }
}

export function outcomeMessage(result: ApplyResult, name: string): SaveMessage {
  if (result.outcome === 'submitted_for_review')
    return {
      tone: 'neutral',
      text: 'Submitted for review. An admin has to approve it before it goes live — it is not readable by agents yet.',
    }
  const slug = (result.model?.slug as string | undefined) || result.slug || name
  return {
    tone: 'neutral',
    text: 'Published. It is live and agents can read it now.',
    link: { label: `Open ${slug}`, href: `/semantic-layer/${encodeURIComponent(slug)}` },
  }
}

function detailFields(detail: unknown): { code: string; message: string; errors: unknown } {
  if (typeof detail === 'string') return { code: detail, message: '', errors: undefined }
  if (!detail || typeof detail !== 'object') return { code: '', message: '', errors: undefined }
  const d = detail as Record<string, unknown>
  const code = [d.code, d.kind, d.error].find((value) => typeof value === 'string') as
    | string
    | undefined
  return {
    code: code ?? '',
    message: typeof d.message === 'string' ? d.message : '',
    errors: d.errors,
  }
}

function errorList(errors: unknown): string[] {
  if (Array.isArray(errors))
    return errors.map((item) => (typeof item === 'string' ? item : JSON.stringify(item)))
  if (typeof errors === 'string' && errors) return [errors]
  return []
}

export function saveErrorMessage(error: unknown): SaveMessage {
  if (!(error instanceof ApiError))
    return {
      tone: 'warn',
      text: 'Could not confirm whether the server saved this model. Check the semantic layer or review queue before retrying.',
    }
  const { code, message, errors } = detailFields(error.detail)
  if (error.status === 422)
    return { tone: 'warn', text: 'The document does not validate.', errors: errorList(errors) }
  switch (code) {
    case 'source_owned':
      return {
        tone: 'warn',
        text:
          message ||
          'A model with this name is owned by an imported source, so it cannot be replaced by hand. Pick another name, or edit it upstream.',
      }
    case 'duplicate_pending':
      return {
        tone: 'warn',
        text: 'You already have a proposal for this name awaiting review. Wait for it, or choose another name.',
      }
    case 'stale_document':
      return {
        tone: 'warn',
        text: message || 'This model changed since the page loaded. Reload and reapply your edits.',
      }
    case 'studio_disabled':
      return {
        tone: 'warn',
        text: 'Submitting for review is switched off on this instance. Ask an admin to turn it on, or to author the model for you. Nothing was written.',
      }
    default:
      return {
        tone: 'warn',
        text: `Save failed (${code || error.status}). Nothing was written.${message ? ` ${message}` : ''}`,
      }
  }
}

import { ApiError } from '../../api/errors'
import { errorStatus } from './api'
import { requestErrorCopy } from './errorCopy'

export const DATA_ACCEPT = {
  'text/csv': ['.csv'],
  'application/octet-stream': ['.parquet'],
  'application/vnd.ms-excel': ['.xls'],
  'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet': ['.xlsx'],
}

export const TABLE_ACCEPT = {
  'text/csv': ['.csv'],
  'application/octet-stream': ['.parquet'],
  'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet': ['.xlsx'],
}

export const STORE_ACCEPT = {
  'application/zip': ['.zip'],
  'application/octet-stream': ['.skill'],
}

export const STORE_MAX_BYTES = 50 * 1024 * 1024

export const dataUploadError = (brand: string, error: unknown) => {
  const status = errorStatus(error)
  if (status === 413) return 'File too large — max 20 MB per chat upload.'
  if (status === 415) return 'File type not allowed for data uploads. Use CSV, Parquet, or Excel.'
  return requestErrorCopy(brand, error, 'Upload failed.').text
}

export const mediaUploadError = (brand: string, error: unknown) =>
  errorStatus(error) === 413
    ? 'File too large — max 20 MB per chat upload.'
    : requestErrorCopy(brand, error, 'Upload failed.').text

export const tableNameFromFile = (name: string) =>
  name
    .replace(/\.[^.]+$/, '')
    .replace(/[^A-Za-z0-9_]/g, '_')
    .replace(/_+/g, '_')
    .replace(/^_|_$/g, '') || 'upload'

export interface StoreOutcomeInput {
  share: boolean
  stack: 'added' | 'pending' | 'failed' | 'skipped'
}

export const storeHome = (label: string) =>
  label === 'Library'
    ? { name: label, yours: 'your Library', the: 'the Library' }
    : { name: label, yours: label, the: label }

export const storeSavedCopy = ({ share, stack }: StoreOutcomeInput, label: string) => {
  const home = storeHome(label)
  const head = share
    ? `Submitted to the Store for review. It's in your ${home.name} now.`
    : `Saved to your ${home.name}, private to you.`
  if (stack === 'added') return `${head} Turned on for you.`
  if (stack === 'pending') return `${head} Turn it on once the review approves it.`
  if (stack === 'failed') return `${head} Could not turn it on — do it from ${home.the}.`
  return head
}

export const storeError = (brand: string, error: unknown, share: boolean) => {
  const status = errorStatus(error)
  if (status === 409) return 'A Store entity with this name already exists under your account.'
  const detail = error instanceof ApiError ? error.detail : undefined
  const code =
    typeof detail === 'object' && detail !== null && 'code' in detail ? String(detail.code) : ''
  if (code === 'validation_failed')
    return 'Bundle did not pass review. Fix the issues and upload again.'
  if (code === 'security_blocked') return 'Upload blocked: security review found risky patterns.'
  const fallback = share ? 'Submission failed.' : 'Save failed.'
  return requestErrorCopy(brand, error, fallback).text
}

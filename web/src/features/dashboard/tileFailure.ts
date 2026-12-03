import { ApiError } from '../../api/errors'
import { apiErrorCode, humanError } from '../../api/errorMessages'
import type { TileCandidate, TileData } from './api'
import type { CandidateFailure } from './candidateFix'
import { failureFix, humanFailure, tileBlocked } from './tileView'

export function tileFailure(
  error: unknown,
  dataMode?: TileCandidate['data_mode'],
): { message: string; detail?: string } {
  const detail = error instanceof ApiError ? error.detail : undefined
  const raw =
    detail && typeof detail === 'object' && 'message' in detail
      ? (detail as { message?: unknown }).message
      : undefined
  const text = typeof raw === 'string' && raw ? raw : humanError(error)
  return {
    message: humanFailure({
      code: apiErrorCode(error),
      status: error instanceof ApiError ? error.status : undefined,
      text,
      dataMode,
    }),
    detail: text || undefined,
  }
}

export const FAILED_TITLE = 'Couldn’t load'

export const shortTitle = (title: string) =>
  title === tileBlocked(undefined).title ? FAILED_TITLE : title

export function valueFailure(
  value: TileData,
  detail: string | undefined,
  dataMode: TileCandidate['data_mode'] | undefined,
): CandidateFailure {
  return {
    fix: failureFix({ text: detail, dataMode }),
    detail,
    connection: value.error_connection?.key,
  }
}

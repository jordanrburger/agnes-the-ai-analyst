import { ApiError } from '../../../api/errors'
import { refusalText } from '../format'

export type { ApiClient } from '../../../api/client'

type Result<T> = Promise<{ data?: T; error?: unknown; response: Response }>

export async function call<T>(p: Result<T>): Promise<T> {
  const { data, error, response } = await p
  if (error !== undefined || !response.ok) {
    throw new ApiError(refusalText(error, response.status), response.status)
  }
  return data as T
}

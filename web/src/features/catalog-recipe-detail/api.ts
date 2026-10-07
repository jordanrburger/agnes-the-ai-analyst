import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { RecipeDetail } from './types'

export function recipeDetailApi(api: ApiClient) {
  return {
    get: (slug: string): Promise<RecipeDetail> =>
      unwrap(api.GET('/api/recipes/{slug}/detail', { params: { path: { slug } } })),
  }
}

import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { components } from '../../api/schema'

export type AdminRecipe = components['schemas']['RecipeOut']
export type UpdateRecipe = components['schemas']['UpdateRecipeRequest']

export function adminRecipeApi(api: ApiClient) {
  return {
    get: (recipeId: string): Promise<AdminRecipe> =>
      unwrap(
        api.GET('/api/admin/recipes/{recipe_id}', { params: { path: { recipe_id: recipeId } } }),
      ),
    update: (recipeId: string, body: UpdateRecipe): Promise<AdminRecipe> =>
      unwrap(
        api.PUT('/api/admin/recipes/{recipe_id}', {
          params: { path: { recipe_id: recipeId } },
          body,
        }),
      ),
    remove: (recipeId: string): Promise<unknown> =>
      unwrap(
        api.DELETE('/api/admin/recipes/{recipe_id}', { params: { path: { recipe_id: recipeId } } }),
      ),
  }
}

export type AdminRecipeApi = ReturnType<typeof adminRecipeApi>

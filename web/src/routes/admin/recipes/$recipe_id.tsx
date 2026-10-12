import { createFileRoute } from '@tanstack/react-router'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useMemo } from 'react'
import { ToastStack, useToasts } from '../../../components/Toaster'
import { StateView } from '../../../patterns'
import { FormPage } from '../../../patterns/FormPage'
import { adminRecipeApi, type AdminRecipe } from '../../../features/admin-recipe-edit/api'
import {
  deleteAction,
  recipeSection,
  type RecipeSectionDeps,
} from '../../../features/admin-recipe-edit/sections'

export const Route = createFileRoute('/admin/recipes/$recipe_id')({
  component: AdminRecipeEditRoute,
})

function AdminRecipeEditRoute() {
  const { recipe_id } = Route.useParams()
  const { api, bootstrap } = Route.useRouteContext()
  const client = useMemo(() => adminRecipeApi(api), [api])
  const queryClient = useQueryClient()
  const { toasts, toast } = useToasts()
  const queryKey = ['admin-recipe', recipe_id] as const
  const query = useQuery({ queryKey, queryFn: () => client.get(recipe_id) })

  useEffect(() => {
    if (query.data) {
      document.title = `${query.data.title} — Edit recipe — ${bootstrap.instance.name}`
    }
  }, [query.data, bootstrap.instance.name])

  const deps: RecipeSectionDeps = {
    client,
    saved: async (fresh: AdminRecipe) => {
      queryClient.setQueryData(queryKey, fresh)
      await queryClient.invalidateQueries({ queryKey: ['catalog-recipe-detail', fresh.slug] })
      toast('Recipe saved', 'success')
    },
    removed: () => {
      window.location.assign('/library?section=recipe')
    },
  }

  return (
    <FormPage<AdminRecipe>
      query={query}
      header={(recipe) => ({
        eyebrow: 'Recipe',
        title: recipe.title,
        back: { href: `/catalog/r/${recipe.slug}`, label: 'Recipe page' },
      })}
      sections={(recipe) => [recipeSection(recipe, deps)]}
      danger={(recipe) => [deleteAction(recipe, deps)]}
      loading="Loading recipe…"
      failed={<StateView state="failed" message="Failed to load this recipe." />}
    >
      <ToastStack toasts={toasts} />
    </FormPage>
  )
}

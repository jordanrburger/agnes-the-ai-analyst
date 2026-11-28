import { createFileRoute } from '@tanstack/react-router'
import { useQuery } from '@tanstack/react-query'
import { useEffect } from 'react'
import { detailBackFor } from '../../../bootstrap'
import { DetailPage, type PageHeaderStatus } from '../../../patterns'
import { StateView } from '../../../patterns/StateView'
import { headerActions } from '../../../features/catalog-recipe-detail/HeaderActions'
import { recipeDetailApi } from '../../../features/catalog-recipe-detail/api'
import { mainSections, recipeFacts } from '../../../features/catalog-recipe-detail/sections'
import type { RecipeDetail } from '../../../features/catalog-recipe-detail/types'
import { brandNames } from '../../../brand'

const RECIPE_STATUS: Record<string, PageHeaderStatus | undefined> = {
  draft: { label: 'Draft', tone: 'draft' },
  poc: { label: 'Proof of concept', tone: 'draft' },
  'coming-soon': { label: 'Coming soon', tone: 'unavailable' },
}

const FALLBACK_BACK = { href: '/library?section=recipe', label: 'All recipes' }

export const Route = createFileRoute('/catalog/r/$slug')({
  component: CatalogRecipeDetailRoute,
})

function CatalogRecipeDetailRoute() {
  const { slug } = Route.useParams()
  const { api, bootstrap } = Route.useRouteContext()
  const client = recipeDetailApi(api)
  const canChat = bootstrap.user.can_chat === true

  const query = useQuery({
    queryKey: ['catalog-recipe-detail', slug],
    queryFn: () => client.get(slug),
  })

  useEffect(() => {
    if (query.data) {
      document.title = `${query.data.title} — Recipe — ${bootstrap.instance.name}`
    }
  }, [query.data, bootstrap.instance.name])

  const brand = brandNames(bootstrap.instance).short
  const back = detailBackFor(bootstrap, `/catalog/r/${slug}`) ?? FALLBACK_BACK

  return (
    <DetailPage<RecipeDetail>
      query={query}
      header={(recipe) => ({
        eyebrow: 'Recipe',
        kind: 'recipe',
        title: recipe.title,
        subtitle: recipe.description || undefined,
        back,
        status: RECIPE_STATUS[recipe.status],
        facts: recipeFacts(recipe),
        ...headerActions({
          recipeTitle: recipe.title,
          brand,
          sql: recipe.sql_template,
          canChat,
          editHref: bootstrap.user.is_admin ? `/admin/recipes/${recipe.id}` : undefined,
        }),
      })}
      sections={(recipe) => mainSections(recipe, brand, canChat, api)}
      wide
      variant="showcase"
      loading="Loading recipe…"
      failed={<StateView state="failed" message="Failed to load this recipe." />}
      notFound={<StateView state="not_found" message="This recipe no longer exists." />}
    />
  )
}

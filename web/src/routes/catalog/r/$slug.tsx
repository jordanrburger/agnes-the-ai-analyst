import { createFileRoute } from '@tanstack/react-router'
import { Button } from '@keboola/design'
import { SparklesIcon } from '@keboola/design/icons'
import { useQuery } from '@tanstack/react-query'
import { useEffect } from 'react'
import { detailBackFor } from '../../../bootstrap'
import { DetailPage } from '../../../patterns'
import { StateView } from '../../../patterns/StateView'
import { recipeDetailApi } from '../../../features/catalog-recipe-detail/api'
import { asideSections, mainSections } from '../../../features/catalog-recipe-detail/sections'
import type { RecipeDetail } from '../../../features/catalog-recipe-detail/types'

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

  const brand = bootstrap.instance.brand_short || bootstrap.instance.brand || 'Agnes'
  const back = detailBackFor(bootstrap, `/catalog/r/${slug}`) ?? FALLBACK_BACK

  return (
    <DetailPage<RecipeDetail>
      query={query}
      header={(recipe) => ({
        title: recipe.title,
        subtitle: recipe.description || undefined,
        back,
        actions: canChat ? (
          <Button asChild variant="primary">
            <a
              className="page-header__action-button"
              href={`/chat?q=${encodeURIComponent(`Walk me through the ${recipe.title} recipe and adapt it to my data.`)}`}
            >
              <SparklesIcon className="tw:size-4" aria-hidden="true" />
              Ask {brand}
            </a>
          </Button>
        ) : undefined,
      })}
      sections={mainSections}
      aside={(recipe) => asideSections(recipe, brand)}
      loading={<StateView state="loading" message="Loading recipe…" />}
      failed={<StateView state="failed" message="Failed to load this recipe." />}
      notFound={<StateView state="not_found" message="This recipe no longer exists." />}
    />
  )
}

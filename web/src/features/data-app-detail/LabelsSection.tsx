import { useQuery, useQueryClient } from '@tanstack/react-query'
import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import { TagsEditor } from '../../patterns'
import { toast } from '../../patterns/toast'
import { DETAIL_QUERY_KEY } from './keys'
import type { DataAppDetail } from './types'

interface TagCount {
  tag: string
  count: number
}

const COUNTS_KEY = ['data-app-labels', 'counts'] as const

async function labelCounts(api: ApiClient): Promise<TagCount[]> {
  const [apps, pages] = await Promise.all([
    unwrap(api.GET('/api/data-apps/labels')).then((r) =>
      r.data.map(({ label, count }) => ({ tag: label, count })),
    ),
    unwrap(api.GET('/api/artifacts/tags'))
      .then((r) => r.data)
      .catch(() => [] as TagCount[]),
  ])
  const counts = new Map<string, number>()
  for (const { tag, count } of [...apps, ...pages]) counts.set(tag, (counts.get(tag) ?? 0) + count)
  return [...counts]
    .map(([tag, count]) => ({ tag, count }))
    .sort((a, b) => a.tag.localeCompare(b.tag))
}

export function LabelsSection({ api, app }: { api: ApiClient; app: DataAppDetail }) {
  const queryClient = useQueryClient()
  const counts = useQuery({ queryKey: COUNTS_KEY, queryFn: () => labelCounts(api) })
  const labels = app.my_labels
  if (!labels)
    return (
      <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
        Labels aren&rsquo;t available for this account.
      </p>
    )
  return (
    <div className="tw:flex tw:flex-col tw:gap-2">
      <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
        Only you see your labels. They are the same labels you put on pages, so one label covers
        pages and apps together.
      </p>
      <TagsEditor
        value={labels}
        tagCounts={counts.data ?? []}
        noun="label"
        onChange={async (change) => {
          const saved = await unwrap(
            api.PUT('/api/data-apps/{slug}/labels', {
              params: { path: { slug: app.slug } },
              body: change,
            }),
          ).catch((error: unknown) => {
            toast('Could not save your labels', 'error')
            throw error
          })
          await Promise.all([
            queryClient.invalidateQueries({ queryKey: DETAIL_QUERY_KEY(app.slug) }),
            queryClient.invalidateQueries({ queryKey: ['data-apps'] }),
            queryClient.invalidateQueries({ queryKey: COUNTS_KEY }),
          ])
          return saved
        }}
      />
    </div>
  )
}

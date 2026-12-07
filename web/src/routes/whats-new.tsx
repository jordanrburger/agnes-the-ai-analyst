import { createFileRoute } from '@tanstack/react-router'
import { useQuery } from '@tanstack/react-query'
import { useEffect, useMemo } from 'react'
import { CollapsibleList } from '../patterns/CollapsibleList'
import { DetailPage, LoadFailed, type DetailSection } from '../patterns'
import { Pager } from '../patterns/Pager'
import { ProseHtml, useScrollToHash } from '../patterns/ProseView'
import { StateView } from '../patterns/StateView'
import { newsApi } from '../features/news/api'
import {
  PREVIEW_ENTRIES,
  versionLabel,
  whatsNewApi,
  type WhatsNew,
  type WhatsNewVersion,
} from '../features/whats-new/api'
import { CurrentVersionTag, EntryTag } from '../features/whats-new/tags'
import { useValidatedSearch } from '../useValidatedSearch'

type WhatsNewSearch = { page?: number }

function validateSearch(raw: Record<string, unknown>): WhatsNewSearch {
  const page = Number(raw.page)
  return { page: Number.isInteger(page) && page > 1 ? page : undefined }
}

export const Route = createFileRoute('/whats-new')({
  validateSearch,
  component: WhatsNewRoute,
})

function versionBody(version: WhatsNewVersion) {
  if (version.sections.length === 0) {
    return <StateView state="empty" message="No user-facing changes in this release." />
  }
  return (
    <CollapsibleList
      search={{ text: (item) => item.words, noun: { one: 'change', other: 'changes' } }}
      label={`Changes in ${version.is_build ? 'this build' : version.version}`}
      initialCount={PREVIEW_ENTRIES}
      wrap
      items={version.sections.flatMap((section) =>
        section.entries.map((entry, index) => ({
          id: `${section.name}-${index}`,
          words: [section.name, entry.headline],
          group: section.name,
          summary: (
            <>
              <EntryTag
                section={section.name}
                breaking={entry.breaking}
                removed={section.is_removed}
              />
              <ProseHtml inline html={entry.headline_html} />
            </>
          ),
          detail: entry.detail_html ? <ProseHtml html={entry.detail_html} /> : undefined,
        })),
      )}
    />
  )
}

function versionSection(
  version: WhatsNewVersion,
  data: WhatsNew,
  hasBuild: boolean,
): DetailSection {
  const build = data.running_build ? ` · ${data.running_build}` : ''
  const current = version.is_build || (version.version === data.running_version && !hasBuild)
  return {
    id: version.is_build ? 'this-build' : `v${version.version}`,
    title: version.is_build ? 'This build' : version.version,
    meta: version.is_build
      ? `since ${data.running_version}${build} · not yet in a numbered release`
      : (version.date ?? undefined),
    badges: current ? <CurrentVersionTag /> : undefined,
    body: versionBody(version),
  }
}

function WhatsNewRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const { page = 1 } = useValidatedSearch(Route)
  const client = useMemo(() => whatsNewApi(api), [api])
  const news = useMemo(() => newsApi(api), [api])
  const changelog = useQuery({ queryKey: ['whats-new', page], queryFn: () => client.page(page) })
  const shownNumber = changelog.data?.page ?? page
  const pinned = useQuery({
    queryKey: ['news'],
    queryFn: () => news.published(),
    retry: false,
    enabled: shownNumber === 1 && bootstrap.news === true,
  })
  useScrollToHash(changelog.data !== undefined)

  useEffect(() => {
    document.title = `What's new — ${bootstrap.instance.name || 'AI Harness'}`
  }, [bootstrap.instance.name])

  return (
    <DetailPage<WhatsNew>
      wide
      query={changelog}
      header={(data) => ({
        eyebrow: 'Release notes',
        title: "What's new",
        subtitle: `You're on ${versionLabel(data.running_version)}${data.running_build ? ` · build ${data.running_build}` : ''}`,
      })}
      sections={(data) => {
        const hasBuild = data.versions.some((v) => v.is_build)
        const sections: DetailSection[] = []
        if (shownNumber === 1 && pinned.data) {
          const item = pinned.data
          sections.push({
            id: 'news',
            title: 'From your team',
            body: (
              <>
                {item.intro && <ProseHtml html={item.intro} />}
                <ProseHtml html={item.content} />
              </>
            ),
          })
        }
        if (data.versions.length === 0) {
          sections.push({
            id: 'empty',
            title: 'Release notes',
            frame: false,
            body: (
              <StateView state="empty" message="No release notes are bundled with this build." />
            ),
          })
        }
        return [...sections, ...data.versions.map((v) => versionSection(v, data, hasBuild))]
      }}
      loading="Loading release notes…"
      failed={<LoadFailed what="the release notes" query={changelog} />}
      notFound={<StateView state="empty" message="No release notes are bundled with this build." />}
    >
      {changelog.data && (
        <Pager
          label="Release pages"
          page={shownNumber}
          totalPages={changelog.data.total_pages ?? 1}
          previousLabel="← Newer"
          nextLabel="Older →"
        />
      )}
    </DetailPage>
  )
}

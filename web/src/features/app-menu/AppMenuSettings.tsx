import { useMemo, type ReactNode } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Button, Combobox } from '@keboola/design'
import type { ApiClient } from '../../api/client'
import { ApiError } from '../../api/errors'
import { matchesAllTerms } from '../../patterns/quickFilter'
import { ReorderList } from '../../patterns/ReorderList'
import { StateView } from '../../patterns/StateView'
import { toast } from '../../patterns/toast'
import type { FormSections } from '../../patterns/FormPage'
import { dataAppDetailApi } from '../data-app-detail/api'
import { AGENT_ACCESS_QUERY_KEY } from '../data-app-detail/keys'
import { ROOT_TAB } from '../data-app-view/model'
import { quickSearchKeys } from '../quick-search/api'
import { appMenuApi } from './api'
import { useBrand } from '../../brand'
import { APP_MENU_KEY, APP_MENU_LABEL_MAX, APP_MENU_MAX_ITEMS, moveItem, sectionOf } from './model'

interface Page {
  id: string
  label: string
  path: string
}

const pathOnly = (path: string) => path.split('?', 1)[0]?.replace(/\/+$/, '') || '/'

function readIds(value: string): string[] {
  try {
    const parsed: unknown = JSON.parse(value)
    return Array.isArray(parsed) ? parsed.filter((id): id is string => typeof id === 'string') : []
  } catch {
    return []
  }
}

function PagePicker({
  label,
  help,
  pages,
  value,
  onChange,
  errors,
}: {
  label: string
  help: ReactNode
  pages: Page[]
  value: string
  onChange: (value: string) => void
  errors: string[]
}) {
  const chosen = readIds(value)
  const byId = new Map(pages.map((page) => [page.id, page]))
  const set = (ids: string[]) => onChange(JSON.stringify(ids))
  const rest = pages.filter((page) => !chosen.includes(page.id))
  const chosenPaths = new Set(
    pages.filter((page) => chosen.includes(page.id)).map((page) => pathOnly(page.path)),
  )
  const leftOut = rest.filter((page) => !chosenPaths.has(pathOnly(page.path)))
  const full = chosen.length >= APP_MENU_MAX_ITEMS
  return (
    <div className="tw:flex tw:flex-col tw:gap-2">
      <div>
        <p className="tw:text-sm tw:font-medium">{label}</p>
        {help ? <p className="tw:text-xs tw:text-muted-foreground">{help}</p> : null}
      </div>
      <ReorderList
        label="Pages in the menu"
        items={chosen.map((id) => ({
          id,
          title: byId.get(id)?.label ?? id,
          menu: [
            {
              label: 'Take out of the menu',
              onSelect: () => set(chosen.filter((other) => other !== id)),
            },
          ],
        }))}
        onMove={(from, to) => set(moveItem(chosen, from, to))}
        empty="No pages yet. Add the pages people should reach from the menu."
      />
      {errors.length > 0 && (
        <p role="alert" className="tw:text-sm tw:text-destructive">
          {errors[0]}
        </p>
      )}
      {leftOut.length > 0 && (
        <p className="tw:text-xs tw:text-muted-foreground">
          {leftOut.length === 1
            ? 'The one page you leave out stays off the menu; people still reach it from links inside the app.'
            : `The ${leftOut.length} pages you leave out stay off the menu; people still reach them from links inside the app.`}
        </p>
      )}
      {rest.length > 0 &&
        (full ? (
          <p className="tw:text-xs tw:text-muted-foreground">
            {`A section holds up to ${APP_MENU_MAX_ITEMS} pages. Take one out to add another.`}
          </p>
        ) : (
          <Combobox<Page>
            aria-label="Add a page"
            placeholder="Add a page…"
            items={rest}
            value={null}
            filter={(page, query) => matchesAllTerms(page.label, query)}
            itemToStringLabel={(page) => page.label}
            isItemEqualToValue={(a, b) => a.id === b.id}
            onValueChange={(page) => page && set([...chosen, page.id])}
          />
        ))}
    </div>
  )
}

function audience(visibility: AppVisibility): string {
  if (visibility === 'workspace') return 'The section shows to everyone in this workspace.'
  if (visibility === 'shared')
    return 'The section shows to everyone in the groups this app is shared with, plus its owner, collaborators and admins.'
  return 'This app is private, so the section shows only to people who can already open it: its owner, collaborators and admins. Share the app under Access to show the section to more people.'
}

type AppVisibility = 'private' | 'shared' | 'workspace'

export function AppMenuSettings({
  api,
  slug,
  appName,
  visibility,
  form,
}: {
  api: ApiClient
  slug: string
  appName: string
  visibility: AppVisibility
  form: FormSections
}) {
  const brand = useBrand()
  const queryClient = useQueryClient()
  const client = useMemo(() => appMenuApi(api), [api])
  const access = useQuery({
    queryKey: AGENT_ACCESS_QUERY_KEY(slug),
    queryFn: () => dataAppDetailApi(api).agentAccess(slug),
    retry: false,
  })
  const menu = useQuery({
    queryKey: APP_MENU_KEY,
    queryFn: () => client.list(),
    retry: false,
  })
  if (access.isError || menu.isError)
    return (
      <StateView
        size="inline"
        state="failed"
        message="Couldn't load this app's pages or the left menu. Nothing was changed."
        action={
          <Button
            type="button"
            variant="secondary"
            onClick={() => {
              void access.refetch()
              void menu.refetch()
            }}
          >
            Try again
          </Button>
        }
      />
    )
  if (access.isPending || menu.isPending)
    return <StateView size="inline" state="loading" message="Loading the app's pages…" />
  const pages: Page[] = (access.data?.tabs ?? [])
    .filter((tab) => tab.id !== ROOT_TAB)
    .map((tab) => ({ id: tab.id, label: tab.label, path: tab.path }))
  if (pages.length === 0)
    return (
      <p className="tw:text-muted-foreground">
        This app declares no pages. Its agnes-config/views.json lists pages under tabs; once it
        does, you can put them in the left menu here.
      </p>
    )
  const current = sectionOf(menu.data?.sections, slug)
  return form.body(
    {
      id: 'app-menu',
      title: 'Left menu',
      disableSubmitUntilDirty: true,
      intro: (
        <>
          <p>{audience(visibility)}</p>
          <p>
            While it&apos;s on, the app hides its own sidebar inside {brand.full}. Pins people made
            of these pages are hidden while the section lists them, and come back if you remove it.
          </p>
        </>
      ),
      fields: [
        { kind: 'toggle', name: 'shown', label: 'Show in the left menu' },
        {
          kind: 'text',
          name: 'label',
          label: 'Section name',
          placeholder: 'Financial',
          maxLength: APP_MENU_LABEL_MAX,
          visibleWhen: (values) => values.shown === true,
        },
        {
          kind: 'custom',
          name: 'pages',
          label: 'Pages',
          help: 'Drag to change the order, or use each page’s menu.',
          visibleWhen: (values) => values.shown === true,
          render: (field) => (
            <PagePicker
              label={field.label}
              help={field.help}
              pages={pages}
              value={field.value}
              onChange={field.onChange}
              errors={field.errors}
            />
          ),
        },
      ],
      values: {
        shown: current !== null,
        label: current?.label ?? appName,
        pages: JSON.stringify(current?.items.map((item) => item.tab_id) ?? []),
      },
      submitConfirm: (values) =>
        values.shown !== true && current
          ? {
              title: `Remove “${current.label}” from the left menu?`,
              body: `Everyone loses the ${current.label} section and its page list, and the app shows its own sidebar again. You can set it up again later.`,
              label: 'Remove section',
            }
          : null,
      onSubmit: async (values) => {
        if (values.shown !== true) {
          if (current) {
            await client.remove(slug)
            toast('Removed from the left menu', 'success')
          }
        } else {
          const label = typeof values.label === 'string' ? values.label.trim() : ''
          const ids = readIds(typeof values.pages === 'string' ? values.pages : '[]')
          const missing = [
            ...(label === '' ? [{ field: 'label', message: 'Name the section.' }] : []),
            ...(ids.length === 0 ? [{ field: 'pages', message: 'Add at least one page.' }] : []),
          ]
          if (missing.length > 0) throw new ApiError('Check the highlighted fields.', 422, missing)
          await client.save(slug, { label, tab_ids: ids, position: 0 })
          toast('Saved to the left menu', 'success')
        }
        await Promise.all([
          queryClient.invalidateQueries({ queryKey: APP_MENU_KEY }),
          queryClient.invalidateQueries({ queryKey: quickSearchKeys.sources }),
        ])
      },
    },
    `${slug}:${current ? current.label : ''}:${current?.items.map((i) => i.tab_id).join(',') ?? ''}`,
  )
}

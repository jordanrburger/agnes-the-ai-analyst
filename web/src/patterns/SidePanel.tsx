import { Sheet } from '@keboola/design'
import { useRef, type ReactNode } from 'react'

export interface SidePanelProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  /** `@keboola/design`'s `SheetHeader` types its own `title` as `ReactNode`
      but spreads `ComponentProps<'div'>` alongside it, so the prop the type
      checker actually accepts is the intersection with the native `<div
      title>` tooltip attribute — in practice a plain string. */
  title: string
  /** A line under the title — a status badge, an id, a "last synced" stamp.
      Omit while there is nothing to say yet (e.g. still loading). */
  subtitle?: ReactNode
  /** The record's content: its fields once loaded, or a `StateView` while
      the caller's own query is loading/failed — the same "caller supplies
      the state node" contract `DetailPage`'s `loading`/`failed`/`notFound`
      props already use, so a route holding a `QueryLike` needs no new
      derivation to fill this. */
  children: ReactNode
  /** Footer action buttons (Edit / Delete / …). Omitted while there is
      nothing to act on yet. */
  footer?: ReactNode
}

function spaPortalContainer(): HTMLElement | undefined {
  if (typeof document === 'undefined') return undefined
  // The scoping boundary `docs/frontend-spa.md` names as the reason the DS
  // `Modal` was rejected for this codebase: its `Content` has no `container`
  // prop, so it would portal straight to `document.body`, outside
  // `.tailwindcss-preflight`. `SheetContent` DOES take one — pointing it here
  // keeps Tailwind preflight and the DS's scoped tokens off the rest of the
  // shell, exactly like every other SPA-mounted piece.
  return document.querySelector<HTMLElement>('[data-agnes-spa-portal]') ?? undefined
}

/** A right-side record panel over an `IndexPage`'s list — a thin wrapper
    over `@keboola/design`'s `Sheet` (itself a Radix `Dialog` under the
    `side="right"` variant), so Escape-to-close and the focus trap while open
    come for free. Returning focus to whatever opened it does NOT come for
    free here: Radix's own restore is wired to `Dialog.Trigger`, and this
    pattern is controlled from entirely outside — opened by a row click, a
    `rowActions` button, or a deep link with no opener element at all — so
    there is often no `Trigger` to wire. This component saves
    `document.activeElement` itself the moment `open` flips true (during
    render, before `Sheet.Content` mounts and Radix's own open-autofocus can
    move focus into the panel) and restores it via its own
    `onCloseAutoFocus`, which also cancels Radix's Trigger-based default so
    the two never race.

    Controlled (`open`/`onOpenChange`) rather than owning its own state,
    so a route can drive it from a URL search param and make the open panel
    a deep link:

    ```tsx
    type Search = { record?: string }
    function validateSearch(raw: Record<string, unknown>): Search {
      return raw.record == null ? {} : { record: String(raw.record) }
    }
    export const Route = createFileRoute('/admin/widgets')({ validateSearch, component: Page })
    function Page() {
      const navigate = Route.useNavigate()
      const { record } = Route.useSearch()
      return (
        <IndexPage
          body={{ onRowActivate: (row) => navigate({ search: { record: row.id } }) }}
          {...listProps}
        >
          <SidePanel
            open={record != null}
            onOpenChange={(next) => navigate({ search: { record: next ? record : undefined } })}
            title={record ?? ''}
          >
            {content}
          </SidePanel>
        </IndexPage>
      )
    }
    ```

    A link to `?record=<id>` then opens the same panel a row click would —
    and closing it (Escape, the header's close button, or an explicit
    `onOpenChange(false)`) clears the param rather than merely hiding the
    panel, so the URL never claims a panel is open when it is not. See
    `SidePanel.test.tsx` for this wired up against a real router. */
export function SidePanel({
  open,
  onOpenChange,
  title,
  subtitle,
  children,
  footer,
}: SidePanelProps) {
  const openerRef = useRef<HTMLElement | null>(null)
  const wasOpenRef = useRef(open)
  // A ref update during render, not an effect: an effect would run after
  // `Sheet.Content` has already mounted and Radix's own mount-autofocus has
  // already moved focus into the panel (e.g. onto the header's close
  // button), which is too late to capture the real opener.
  if (open && !wasOpenRef.current) {
    openerRef.current =
      document.activeElement instanceof HTMLElement ? document.activeElement : null
  }
  wasOpenRef.current = open

  return (
    <Sheet open={open} onOpenChange={onOpenChange}>
      <Sheet.Content
        side="right"
        container={spaPortalContainer()}
        onCloseAutoFocus={(event) => {
          event.preventDefault()
          openerRef.current?.focus()
        }}
      >
        <Sheet.Header title={title} description={subtitle} />
        <Sheet.Body>{children}</Sheet.Body>
        {footer && <Sheet.Footer>{footer}</Sheet.Footer>}
      </Sheet.Content>
    </Sheet>
  )
}

import { useEffect, useRef, useState } from 'react'
import { Button, Collapsible } from '@keboola/design'
import { useRouterState } from '@tanstack/react-router'
import type { DetailSection } from '../../patterns'
import { SectionCard } from '../../patterns/SectionCard'

export function ArtifactSectionGroup({
  id,
  sections,
  inline = false,
  onRequestOpen,
}: {
  id: string
  sections: DetailSection[]
  inline?: boolean
  onRequestOpen: () => void
}) {
  const locationHash = useRouterState({ select: (state) => state.location.hash })
  const sectionIds = sections.map((section) => section.id).join(',')
  const container = useRef<HTMLDivElement>(null)
  const requestOpen = useRef(onRequestOpen)
  requestOpen.current = onRequestOpen
  const [expanded, setExpanded] = useState<Record<string, boolean>>({})
  useEffect(() => {
    const reveal = () => {
      let anchor: string
      try {
        anchor = decodeURIComponent(window.location.hash.slice(1))
      } catch {
        return
      }
      const target = document.getElementById(anchor)
      if (anchor !== id && (!target || !container.current?.contains(target))) return
      requestOpen.current()
      const section = sectionIds.split(',').find((sectionId) => {
        const element = document.getElementById(sectionId)
        return sectionId === anchor || (target && element?.contains(target))
      })
      if (section) setExpanded((current) => ({ ...current, [section]: true }))
      window.requestAnimationFrame(() => target?.scrollIntoView({ block: 'start' }))
    }
    reveal()
    window.addEventListener('hashchange', reveal)
    return () => window.removeEventListener('hashchange', reveal)
  }, [id, sectionIds, locationHash])
  return (
    <div ref={container} className="tw:flex tw:flex-col tw:gap-4">
      {sections.map((section) =>
        inline && section.id === 'pd-chat' ? (
          <section key={section.id} id={section.id}>
            <Collapsible
              open={expanded[section.id] ?? false}
              onOpenChange={(next) =>
                setExpanded((current) => ({ ...current, [section.id]: next }))
              }
            >
              <Collapsible.Trigger asChild>
                <Button type="button" variant="inline">
                  Configure {section.title} · {section.meta}
                </Button>
              </Collapsible.Trigger>
              <Collapsible.Content forceMount hidden={!(expanded[section.id] ?? false)}>
                {section.body}
              </Collapsible.Content>
            </Collapsible>
          </section>
        ) : inline ? (
          <section key={section.id} id={section.id} className="tw:flex tw:flex-col tw:gap-4">
            {section.title !== 'Access' && (
              <h4 className="tw:m-0 tw:text-base tw:font-semibold">{section.title}</h4>
            )}
            {section.actions}
            {section.description && <p>{section.description}</p>}
            {section.body}
            {section.footer}
          </section>
        ) : (
          <SectionCard
            key={section.id}
            id={section.id}
            title={section.title}
            meta={section.meta}
            description={section.description}
            badges={section.badges}
            actions={section.actions}
            tone={section.tone}
            collapsible="closed"
            open={expanded[section.id] ?? false}
            onOpenChange={(next) => setExpanded((current) => ({ ...current, [section.id]: next }))}
          >
            {section.body}
            {section.footer}
          </SectionCard>
        ),
      )}
    </div>
  )
}

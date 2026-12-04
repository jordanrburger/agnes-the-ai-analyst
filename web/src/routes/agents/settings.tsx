import { createFileRoute, redirect } from '@tanstack/react-router'
import { retiredBuilderTarget } from '../../routeGate'

export const Route = createFileRoute('/agents/settings')({
  beforeLoad: ({ location }) => {
    throw redirect({
      href: retiredBuilderTarget(new URLSearchParams(location.searchStr)),
      replace: true,
    })
  },
})

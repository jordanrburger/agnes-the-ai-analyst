import { createFileRoute, redirect } from '@tanstack/react-router'

export const Route = createFileRoute('/me/personal-agent')({
  beforeLoad: ({ location }) => {
    throw redirect({ href: `/me/artifact-updates${location.searchStr}`, replace: true })
  },
})

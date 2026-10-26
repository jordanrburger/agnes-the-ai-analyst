import type { Page } from '@playwright/test'

const NAME = 'gates-submission'
const DESCRIPTION =
  'Use when a gates run needs a store submission to render: replies with a short greeting so the review page has content.'
const BODY = `# Gates submission

This skill exists so the frontend gates have one store submission to photograph on the admin review pages.

## Steps

1. Greet the user by name when it is known.
2. Say in one sentence what the skill is for.
3. Stop; do not call any tool and do not read any data.
`

async function findSubmission(page: Page): Promise<string | undefined> {
  const list = await page.request.get('/api/admin/store/submissions?limit=100')
  if (!list.ok()) throw new Error(`list submissions: ${list.status()}`)
  const { items } = (await list.json()) as { items: { id: string; name: string }[] }
  return items.find((s) => s.name === NAME)?.id
}

export async function seed(page: Page): Promise<{ path: string }> {
  let id = await findSubmission(page)
  if (!id) {
    const made = await page.request.post('/api/store/entities/from-markdown', {
      data: {
        name: NAME,
        description: DESCRIPTION,
        skill_md: `---\nname: ${NAME}\ndescription: ${DESCRIPTION}\n---\n\n${BODY}`,
      },
    })
    if (made.status() !== 201)
      throw new Error(`create submission: ${made.status()} ${await made.text()}`)
    id = await findSubmission(page)
    if (!id) throw new Error('create submission: no submission row for the new entity')
  }
  return { path: `/admin/store/submissions/${id}` }
}

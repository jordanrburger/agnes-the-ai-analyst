import type { Page } from '@playwright/test'

const NAME = 'gates-marketplace'
const DESCRIPTION =
  'Use when a gates run needs a marketplace item to render: replies with a short greeting so the detail page has content.'
const BODY = `# Gates marketplace item

This skill exists so the frontend gates have one marketplace item to photograph on its detail page.

## Steps

1. Greet the user by name when it is known.
2. Say in one sentence what the skill is for.
3. Stop; do not call any tool and do not read any data.
`

async function findEntity(page: Page): Promise<string | undefined> {
  const list = await page.request.get('/api/store/entities?limit=100')
  if (!list.ok()) throw new Error(`list entities: ${list.status()}`)
  const body = (await list.json()) as { items?: { id: string; name: string }[] }
  return (body.items ?? []).find((e) => e.name === NAME)?.id
}

export async function seed(page: Page): Promise<{ path: string }> {
  let id = await findEntity(page)
  if (!id) {
    const made = await page.request.post('/api/store/entities/from-markdown', {
      data: {
        name: NAME,
        description: DESCRIPTION,
        skill_md: `---\nname: ${NAME}\ndescription: ${DESCRIPTION}\n---\n\n${BODY}`,
      },
    })
    if (made.status() === 409) {
      id = ((await made.json()) as { detail: { entity_id: string } }).detail.entity_id
    } else if (made.status() === 201) {
      id = ((await made.json()) as { id: string }).id
    } else {
      throw new Error(`create entity: ${made.status()} ${await made.text()}`)
    }
  }
  return { path: `/marketplace/flea/${id}` }
}

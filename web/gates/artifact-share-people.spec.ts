import { expect, test, type Page } from '@playwright/test'

const PEOPLE = [
  {
    name: 'Ada Sharegate',
    email: 'ada.sharegate@example.com',
    role: 'Commenter',
    level: 'contribute',
  },
  { name: 'Bo Sharegate', email: 'bo.sharegate@example.com', role: 'Editor', level: 'manage' },
]

async function ensureUser(page: Page, person: { name: string; email: string }) {
  const res = await page.request.post('/api/users', {
    data: { email: person.email, name: person.name },
  })
  if (!res.ok() && res.status() !== 409) throw new Error(`create user: ${res.status()}`)
}

async function createArtifact(page: Page): Promise<string> {
  const res = await page.request.post('/api/artifacts', {
    data: { markdown: `# Share people gate ${Date.now()}\n\nShared with two people.` },
  })
  if (!res.ok()) throw new Error(`create artifact: ${res.status()}`)
  const body: unknown = await res.json()
  if (typeof body !== 'object' || body === null || !('id' in body) || typeof body.id !== 'string')
    throw new Error('create artifact: no id')
  return body.id
}

test('an owner adds two people with roles in the Share dialog and they stay listed', async ({
  page,
}) => {
  for (const person of PEOPLE) await ensureUser(page, person)
  const id = await createArtifact(page)
  await page.goto(`/artifacts/${id}`)
  const section = page.locator('#pd-access')
  await section.getByRole('button', { name: 'Share', exact: true }).click()
  const dialog = page.getByRole('dialog', { name: 'Share' })
  await expect(dialog.getByText('Not shared with any person directly yet.')).toBeVisible()

  for (const person of PEOPLE) {
    await dialog.getByRole('combobox', { name: 'Add a person' }).fill(person.name.slice(0, 3))
    await page.getByRole('option', { name: `${person.name} <${person.email}>` }).click()
    await dialog.getByRole('combobox', { name: `Role for ${person.name}` }).click()
    await page.getByRole('option', { name: person.role, exact: true }).click()
  }
  await expect(dialog.getByText('Saving adds 2 people.')).toBeVisible()
  await dialog.getByRole('button', { name: 'Save', exact: true }).click()
  await expect(dialog.getByText('All changes saved.')).toBeVisible()
  await expect(dialog.getByRole('button', { name: 'Save', exact: true })).toBeDisabled()
  await dialog.getByRole('button', { name: 'Done', exact: true }).click()
  await expect(dialog).toBeHidden()

  const state = await page.request.get(`/api/sharing/artifact/${id}`)
  const users = ((await state.json()) as { users: { email: string; level: string }[] }).users
  expect(users.map((u) => [u.email, u.level]).sort()).toEqual(
    PEOPLE.map((p) => [p.email, p.level]).sort(),
  )

  await page.reload()
  await expect(section.getByText('2 people shared directly').first()).toBeVisible()
  for (const person of PEOPLE) await expect(section.getByText(person.name)).toBeVisible()

  await section.getByRole('button', { name: 'Share', exact: true }).click()
  await expect(dialog.getByText(/Shared with them directly/)).toHaveCount(0)
  for (const person of PEOPLE) {
    await expect(dialog.getByText(person.name, { exact: true })).toBeVisible()
    await expect(dialog.getByRole('combobox', { name: `Role for ${person.name}` })).toHaveText(
      person.role,
    )
  }
  await expect(dialog.getByRole('button', { name: 'Save', exact: true })).toBeDisabled()
})

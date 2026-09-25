import { z } from 'zod'

export const BootstrapSchema = z.object({
  user: z.object({
    id: z.string().nullable(),
    email: z.string().nullable(),
    name: z.string().nullable(),
    is_admin: z.boolean(),
  }),
  csrf_token: z.string(),
  instance: z.object({ name: z.string() }),
  route: z.string(),
  routes: z.array(
    z.object({
      path: z.string(),
      spa: z.boolean(),
      // On a parameterized entry only: the literal paths the server answers ahead of it.
      literal_siblings: z.array(z.string()).optional(),
    }),
  ),
})

export type Bootstrap = z.infer<typeof BootstrapSchema>

export class BootstrapMissingError extends Error {
  constructor() {
    super('#agnes-bootstrap is missing — this page was not rendered by the SPA shell')
  }
}

export function parseBootstrap(text: string): Bootstrap {
  return BootstrapSchema.parse(JSON.parse(text))
}

export function readBootstrap(doc: Document = document): Bootstrap {
  const el = doc.getElementById('agnes-bootstrap')
  if (!el?.textContent) throw new BootstrapMissingError()
  return parseBootstrap(el.textContent)
}

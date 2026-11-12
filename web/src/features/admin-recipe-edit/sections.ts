import type { DangerAction, FormSection, FormValues, SelectOption } from '../../patterns/FormPage'
import type { AdminRecipe, AdminRecipeApi, UpdateRecipe } from './api'

export const STATUS_OPTIONS: SelectOption[] = [
  { value: 'prod', label: 'Published' },
  { value: 'draft', label: 'Draft — admins only' },
  { value: 'poc', label: 'Proof of concept' },
  { value: 'coming-soon', label: 'Coming soon' },
]

function text(values: FormValues, name: string): string {
  const value = values[name]
  return typeof value === 'string' ? value.trim() : ''
}

export function recipeValues(recipe: AdminRecipe): FormValues {
  return {
    title: recipe.title,
    description: recipe.description ?? '',
    status: recipe.status || 'prod',
    sql_template: recipe.sql_template ?? '',
  }
}

const EDITABLE = ['title', 'description', 'status', 'sql_template'] as const

export function updateRequest(values: FormValues, baseline: FormValues): UpdateRecipe {
  const changed: UpdateRecipe = {}
  for (const name of EDITABLE) {
    const value = text(values, name)
    if (value !== text(baseline, name)) changed[name] = value
  }
  return changed
}

export interface RecipeSectionDeps {
  client: AdminRecipeApi
  saved: (recipe: AdminRecipe) => Promise<void>
  removed: () => void
}

export function recipeSection(recipe: AdminRecipe, deps: RecipeSectionDeps): FormSection {
  return {
    id: 'recipe',
    title: 'Recipe',
    description: 'What analysts see on the recipe page and in the Library.',
    values: recipeValues(recipe),
    submitLabel: 'Save recipe',
    fields: [
      {
        kind: 'text',
        name: 'title',
        label: 'Title',
        required: true,
        maxLength: 200,
        pattern: { regex: '\\S', message: 'Enter a title.' },
      },
      {
        kind: 'multiline',
        name: 'description',
        label: 'Description',
        minRows: 3,
        help: 'One or two sentences on what question this recipe answers.',
      },
      {
        kind: 'select',
        name: 'status',
        label: 'Status',
        required: true,
        options: STATUS_OPTIONS,
        help: 'Only a published recipe reaches analysts who have it shared with them.',
      },
      {
        kind: 'code',
        name: 'sql_template',
        label: 'SQL',
        mode: 'text/x-sql',
        help: 'The query analysts copy or adapt in chat.',
      },
      { kind: 'readonly', name: 'slug', label: 'Address', value: `/catalog/r/${recipe.slug}` },
    ],
    onSubmit: async (values) => {
      const fresh = await deps.client.update(recipe.id, updateRequest(values, recipeValues(recipe)))
      await deps.saved(fresh)
    },
  }
}

export function deleteAction(recipe: AdminRecipe, deps: RecipeSectionDeps): DangerAction {
  return {
    id: 'delete-recipe',
    title: 'Delete this recipe',
    description: 'Removes the recipe from the Library and its page for everyone.',
    actionLabel: 'Delete recipe…',
    confirmTitle: `Delete ${recipe.title}?`,
    confirmBody: 'Analysts lose the recipe page and its SQL right away.',
    confirmLabel: 'Delete recipe',
    busyLabel: 'Deleting…',
    onConfirm: async () => {
      await deps.client.remove(recipe.id)
      deps.removed()
    },
  }
}

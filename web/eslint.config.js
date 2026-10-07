import { defineConfig } from 'eslint/config'
import js from '@eslint/js'
import tseslint from 'typescript-eslint'
import reactHooks from 'eslint-plugin-react-hooks'
import globals from 'globals'
import { readFileSync } from 'node:fs'
import { join } from 'node:path'

const baseline = JSON.parse(
  readFileSync(join(import.meta.dirname, 'design-system-baseline.json'), 'utf8'),
)

const innerHtml = {
  selector: "JSXAttribute[name.name='dangerouslySetInnerHTML']",
  message: 'Render JSX; untrusted HTML goes through the server-side sanitiser, never innerHTML.',
}

function colourResults(node) {
  if (!node) return []
  switch (node.type) {
    case 'JSXExpressionContainer':
    case 'TSAsExpression':
    case 'TSSatisfiesExpression':
    case 'TSNonNullExpression':
      return colourResults(node.expression)
    case 'ConditionalExpression':
      return [...colourResults(node.consequent), ...colourResults(node.alternate)]
    case 'LogicalExpression':
      return [...colourResults(node.left), ...colourResults(node.right)]
    case 'SequenceExpression':
      return colourResults(node.expressions.at(-1))
    default:
      return [node]
  }
}

function isGray(node) {
  if (node.type === 'Literal') return node.value === 'gray'
  return (
    node.type === 'TemplateLiteral' &&
    node.expressions.length === 0 &&
    node.quasis[0]?.value.cooked === 'gray'
  )
}

const noLowContrastBadge = {
  meta: {
    type: 'problem',
    messages: {
      gray: 'Badge color="gray" puts white text on #7c8594 (3.7:1, below WCAG AA 4.5:1); use "gray-inverse" for a neutral label, or "gray-darker" for a solid one.',
    },
  },
  create(context) {
    return {
      "JSXOpeningElement[name.name='Badge'] > JSXAttribute[name.name='color']"(attribute) {
        for (const node of colourResults(attribute.value)) {
          if (isGray(node)) context.report({ node, messageId: 'gray' })
        }
      },
    }
  },
}

const agnes = { rules: { 'no-low-contrast-badge': noLowContrastBadge } }

const designSystemInstead = {
  select: 'field.SelectField or MultiComboboxField',
  input: 'TextInput, field.CheckboxField or field.SwitchField',
  button: 'Button or ButtonInline',
  table: 'Table, or the IndexBody pattern',
  textarea: 'Textarea',
}

const nativeElements = Object.entries(designSystemInstead).map(([tag, replacement]) => ({
  selector: `JSXOpeningElement[name.name='${tag}']`,
  message: `Use ${replacement} from @keboola/design (in web/src/features) or a web/src/patterns archetype instead of a native <${tag}> (.claude/rules/frontend-patterns.md).`,
}))

const pageCssMessage =
  'Pages are styled by @keboola/design components and web/src/patterns; page CSS belongs in a pattern (.claude/rules/frontend-patterns.md).'

const pageCss = ['ImportDeclaration', 'ImportExpression'].map((node) => ({
  selector: `${node}[source.value=/\\.css($|\\?)/]`,
  message: pageCssMessage,
}))

const nativeElementFiles = Object.keys(baseline.native_elements)

export default defineConfig([
  {
    ignores: [
      'node_modules/',
      'gates/output/',
      'storybook-static/',
      'src/routeTree.gen.ts',
      'src/api/schema.d.ts',
    ],
  },
  js.configs.recommended,
  ...tseslint.configs.recommended,
  {
    files: ['**/*.{ts,tsx}'],
    plugins: { 'react-hooks': reactHooks },
    languageOptions: { globals: { ...globals.browser, ...globals.node } },
    rules: {
      'react-hooks/rules-of-hooks': 'error',
      'react-hooks/exhaustive-deps': 'error',
      '@typescript-eslint/no-unused-vars': ['error', { argsIgnorePattern: '^_' }],
    },
  },
  {
    files: ['src/routes/**/*.tsx'],
    rules: {
      'no-restricted-imports': [
        'error',
        {
          patterns: [
            {
              group: ['@keboola/design', '@keboola/design/*'],
              message:
                'Routes compose web/src/patterns archetypes; layout and table components belong in a pattern (.claude/rules/frontend-patterns.md).',
            },
          ],
        },
      ],
    },
  },
  {
    files: ['src/routes/**/*.tsx', 'src/patterns/**/*.tsx', 'src/features/**/*.tsx'],
    plugins: { agnes },
    rules: {
      'no-restricted-syntax': ['error', innerHtml],
      'agnes/no-low-contrast-badge': 'error',
    },
  },
  {
    files: ['src/routes/**/*.{ts,tsx}', 'src/features/**/*.{ts,tsx}'],
    ignores: ['**/*.test.{ts,tsx}', ...nativeElementFiles],
    rules: {
      'no-restricted-syntax': ['error', innerHtml, ...nativeElements, ...pageCss],
    },
  },
  {
    files: nativeElementFiles,
    rules: { 'no-restricted-syntax': ['error', innerHtml, ...pageCss] },
  },
])

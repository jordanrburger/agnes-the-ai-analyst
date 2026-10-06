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

const badgeColor = "JSXOpeningElement[name.name='Badge'] > JSXAttribute[name.name='color']"
const grayValue =
  ":matches(Literal[value='gray'], TemplateLiteral[expressions.length=0][quasis.0.value.cooked='gray'])"
const branch = ':matches(.consequent, .alternate)'
const lowContrastBadges = [
  `${badgeColor} > ${grayValue}`,
  `${badgeColor} > JSXExpressionContainer > ${grayValue}`,
  `${badgeColor} > JSXExpressionContainer > ConditionalExpression > ${grayValue}${branch}`,
  `${badgeColor} > JSXExpressionContainer > ConditionalExpression > ConditionalExpression${branch} > ${grayValue}${branch}`,
  `${badgeColor} > JSXExpressionContainer > LogicalExpression > ${grayValue}.right`,
].map((selector) => ({
  selector,
  message:
    'Badge color="gray" puts white text on #7c8594 (3.7:1, below WCAG AA 4.5:1); use "gray-inverse" for a neutral label, or "gray-darker" for a solid one.',
}))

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
    rules: { 'no-restricted-syntax': ['error', innerHtml, ...lowContrastBadges] },
  },
  {
    files: ['src/routes/**/*.{ts,tsx}', 'src/features/**/*.{ts,tsx}'],
    ignores: ['**/*.test.{ts,tsx}', ...nativeElementFiles],
    rules: {
      'no-restricted-syntax': [
        'error',
        innerHtml,
        ...lowContrastBadges,
        ...nativeElements,
        ...pageCss,
      ],
    },
  },
  {
    files: nativeElementFiles,
    rules: { 'no-restricted-syntax': ['error', innerHtml, ...lowContrastBadges, ...pageCss] },
  },
])

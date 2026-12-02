import { defineConfig } from 'eslint/config'
import js from '@eslint/js'
import tseslint from 'typescript-eslint'
import reactHooks from 'eslint-plugin-react-hooks'
import globals from 'globals'
import oxlint from 'eslint-plugin-oxlint'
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

const DISMISS_LABELS = new Set(['Cancel', 'Keep editing'])

function literalText(node) {
  if (node.type === 'Literal') return typeof node.value === 'string' ? node.value : null
  if (node.type === 'TemplateLiteral' && node.expressions.length === 0)
    return node.quasis[0]?.value.cooked ?? null
  return null
}

function buttonLabel(element) {
  const parts = element.children.map((child) => {
    if (child.type === 'JSXText') return child.value
    if (child.type === 'JSXExpressionContainer') return literalText(child.expression)
    return null
  })
  if (parts.some((part) => part === null)) return null
  return parts.join('').trim()
}

const buttonVariant = {
  meta: {
    type: 'problem',
    messages: {
      outline:
        'Button variant="outline" is retired; use "secondary" for a visible non-main action (.claude/rules/frontend-decisions.md D23).',
      dismiss:
        'A Cancel button backs out without doing anything, so it is variant="invisible" (.claude/rules/frontend-decisions.md D23).',
    },
  },
  create(context) {
    return {
      "JSXOpeningElement[name.name='Button']"(opening) {
        const attribute = opening.attributes.find(
          (a) => a.type === 'JSXAttribute' && a.name.name === 'variant',
        )
        const values = attribute ? colourResults(attribute.value) : []
        for (const node of values) {
          if (literalText(node) === 'outline') context.report({ node, messageId: 'outline' })
        }
        const label = buttonLabel(opening.parent)
        if (!label || !DISMISS_LABELS.has(label)) return
        const invisible =
          values.length > 0 && values.every((node) => literalText(node) === 'invisible')
        if (!invisible) context.report({ node: opening, messageId: 'dismiss' })
      },
    }
  },
}

const LOADING_TEXT = /^\s*Loading\b/

function enclosingElement(node) {
  let el = node.parent
  while (el && el.type !== 'JSXElement') el = el.parent
  return el?.openingElement
}

function tagName(opening) {
  const name = opening?.name
  if (!name) return ''
  return name.type === 'JSXMemberExpression' ? name.property.name : (name.name ?? '')
}

function screenReaderOnly(opening) {
  return (opening?.attributes ?? []).some(
    (a) =>
      a.type === 'JSXAttribute' &&
      a.name.name === 'className' &&
      typeof a.value?.value === 'string' &&
      a.value.value.includes('sr-only'),
  )
}

function inAttribute(node) {
  let el = node.parent
  while (el && el.type !== 'JSXAttribute' && el.type !== 'JSXElement') el = el.parent
  return el?.type === 'JSXAttribute'
}

const noLoadingText = {
  meta: {
    type: 'problem',
    messages: {
      text: 'A loading state is a skeleton, not text: pass the query to the archetype, or render <StateView state="loading" message="…" /> in the slot (.claude/rules/frontend-patterns.md, "Loading is the archetype\'s job"). A button\'s own busy label is fine.',
    },
  },
  create(context) {
    const check = (node, value) => {
      if (!LOADING_TEXT.test(value)) return
      const opening = enclosingElement(node)
      if (/button/i.test(tagName(opening)) || screenReaderOnly(opening)) return
      context.report({ node, messageId: 'text' })
    }
    return {
      JSXText(node) {
        check(node, node.value)
      },
      'JSXExpressionContainer Literal'(node) {
        if (typeof node.value === 'string' && !inAttribute(node)) check(node, node.value)
      },
    }
  },
}

const PLURAL_WORD_NAME = /^(one|many|other|singular|plural|noun|word)s?$/i
const COUNTED_ONE = /(^|[^\w.])1 [A-Za-z]/
const COMPARISONS = new Set(['===', '==', '!==', '!='])
const NUMBER_WORDS = new Set([
  'is are',
  'was were',
  'has have',
  'it them',
  'it they',
  'its their',
  'this these',
  'that those',
  'person people',
])

function pluralPair(a, b) {
  const [x, y] = [a.toLowerCase(), b.toLowerCase()]
  if (x === y) return true
  const [short, long] = x.length <= y.length ? [x, y] : [y, x]
  return (
    long === `${short}s` ||
    long === `${short}es` ||
    (short.endsWith('y') && long === `${short.slice(0, -1)}ies`) ||
    NUMBER_WORDS.has(`${x} ${y}`) ||
    NUMBER_WORDS.has(`${y} ${x}`)
  )
}

function pluralVariants(one, other) {
  if (one === other) return false
  const words = (s) => s.split(/\s+/).map((w) => w.replace(/[.,:;!?]+$/, ''))
  const [a, b] = [words(one), words(other)]
  return a.length === b.length && a.every((w, i) => pluralPair(w, b[i] ?? ''))
}

function isOne(node) {
  return node.type === 'Literal' && node.value === 1
}

function pluralWordName(node) {
  if (node.type === 'Identifier') return PLURAL_WORD_NAME.test(node.name)
  if (node.type === 'MemberExpression' && !node.computed)
    return PLURAL_WORD_NAME.test(node.property.name)
  return false
}

function templateText(node) {
  if (node.type === 'Literal' && typeof node.value === 'string') return node.value
  if (node.type === 'TemplateLiteral') return node.quasis.map((q) => q.value.cooked).join(' ')
  return null
}

function picksPluralWords(a, b) {
  const text = (n) =>
    n.type === 'Literal' && typeof n.value === 'string'
      ? n.value
      : n.type === 'TemplateLiteral' && n.expressions.length === 0
        ? n.quasis[0].value.cooked
        : null
  if (pluralWordName(a) || pluralWordName(b))
    return (pluralWordName(a) || text(a) !== null) && (pluralWordName(b) || text(b) !== null)
  if (text(a) !== null && text(b) !== null)
    return pluralVariants(text(a), text(b)) || COUNTED_ONE.test(text(a))
  const [ta, tb] = [templateText(a), templateText(b)]
  return ta !== null && tb !== null && (COUNTED_ONE.test(ta) || COUNTED_ONE.test(tb))
}

const noManualPlural = {
  meta: {
    type: 'problem',
    messages: {
      plural:
        'A count and its word go through pluralize(count, one, other?) or pluralWord(count, one, other?) from web/src/patterns/pluralize, not a `=== 1 ?` ternary (docs/ux-principles/plurals.md).',
    },
  },
  create(context) {
    return {
      ConditionalExpression(node) {
        const test = node.test
        if (test.type !== 'BinaryExpression' || !COMPARISONS.has(test.operator)) return
        if (!isOne(test.left) && !isOne(test.right)) return
        const negated = test.operator === '!==' || test.operator === '!='
        const picked = negated
          ? picksPluralWords(node.alternate, node.consequent)
          : picksPluralWords(node.consequent, node.alternate)
        if (picked) context.report({ node, messageId: 'plural' })
      },
    }
  },
}

const RAW_NUMBER_METHODS = new Set(['toFixed', 'toLocaleString'])

const noRawNumberFormat = {
  meta: {
    type: 'problem',
    messages: {
      raw: 'Numbers, sizes and percents go through formatNumber, formatBytes, formatPercent or formatUsd from web/src/patterns/numberFormat; a date goes through web/src/patterns/timeFormat (docs/ux-principles/numbers.md).',
    },
  },
  create(context) {
    return {
      CallExpression(node) {
        const callee = node.callee
        if (
          callee.type === 'MemberExpression' &&
          !callee.computed &&
          RAW_NUMBER_METHODS.has(callee.property.name)
        )
          context.report({ node, messageId: 'raw' })
      },
      NewExpression(node) {
        const callee = node.callee
        if (
          callee.type === 'MemberExpression' &&
          callee.object.name === 'Intl' &&
          callee.property.name === 'NumberFormat'
        )
          context.report({ node, messageId: 'raw' })
      },
    }
  },
}

const RAW_ERROR_TEXT =
  "MemberExpression[property.name='message']:matches([object.name=/^(e|err|error|reason|cause)$/], [object.property.name='error'])"
const noRawErrorText = {
  meta: {
    type: 'problem',
    schema: [],
    messages: {
      raw: 'An error shown in a Note, StateView, Alert, FormGroup.Error or an error prop reads humanError(error) from web/src/api/errorMessages, never error.message: an API error message can be raw JSON or "HTTP 500" (docs/ux-principles/errors-are-readable.md).',
    },
  },
  create(context) {
    return {
      [`:matches(JSXElement[openingElement.name.name=/^(Note|StateView|Alert)$/], JSXElement[openingElement.name.object.name='FormGroup'][openingElement.name.property.name='Error'], JSXAttribute[name.name=/^(error|errorMessage)$/]) ${RAW_ERROR_TEXT}`]:
        (node) => {
          const inDetails = context.sourceCode
            .getAncestors(node)
            .some((up) => up.type === 'JSXAttribute' && up.name.name === 'details')
          if (!inDetails) context.report({ node, messageId: 'raw' })
        },
    }
  },
}

const noRawRouteSearch = {
  meta: {
    type: 'problem',
    schema: [],
    messages: { raw: 'Read search with useValidatedSearch(Route) and pass it to feature code.' },
  },
  create(context) {
    const report = (node) => context.report({ node, messageId: 'raw' })
    return {
      "MemberExpression[computed=false][property.name='useSearch']": report,
      "MemberExpression[computed=true][property.value='useSearch']": report,
      "ImportDeclaration[source.value='@tanstack/react-router'] > ImportSpecifier:matches([imported.name='useSearch'], [imported.value='useSearch'])":
        report,
      "ObjectPattern > Property:matches([key.name='useSearch'], [key.value='useSearch'])": report,
    }
  },
}

const agnes = {
  rules: {
    'no-raw-number-format': noRawNumberFormat,
    'no-manual-plural': noManualPlural,
    'no-low-contrast-badge': noLowContrastBadge,
    'no-loading-text': noLoadingText,
    'button-variant': buttonVariant,
    'no-raw-error-text': noRawErrorText,
    'no-raw-route-search': noRawRouteSearch,
  },
}

const designSystemInstead = {
  select: 'field.SelectField or MultiComboboxField from @keboola/design',
  input: 'TextInput, field.CheckboxField or field.SwitchField from @keboola/design',
  button: 'Button or ButtonInline from @keboola/design',
  table: 'Table from @keboola/design, or the IndexBody pattern',
  textarea: 'Textarea from @keboola/design',
  a: 'AppLink from web/src/patterns (an in-app path navigates without a reload; an external URL, mailto, a download or a new-tab link falls through to the browser)',
  label: 'Label from @keboola/design',
  details: 'Collapsible or CollapsiblePanel from @keboola/design',
  kbd: 'Kbd from @keboola/design',
  hr: 'Separator from @keboola/design',
}

const nativeElements = Object.entries(designSystemInstead).map(([tag, replacement]) => ({
  selector: `JSXOpeningElement[name.name='${tag}']`,
  message: `Use ${replacement} (in web/src/features) or a web/src/patterns archetype instead of a native <${tag}> (.claude/rules/frontend-patterns.md).`,
}))

const pageCssMessage =
  'Pages are styled by @keboola/design components and web/src/patterns; page CSS belongs in a pattern (.claude/rules/frontend-patterns.md).'

const pageCss = ['ImportDeclaration', 'ImportExpression'].map((node) => ({
  selector: `${node}[source.value=/\\.css($|\\?)/]`,
  message: pageCssMessage,
}))

const clipboardMessage =
  'Copy through `copyText` / `useCopy` / `CopyValue` from web/src/patterns: they confirm the copy and handle a blocked clipboard (docs/ux-principles/copy-confirms.md).'
const clipboard = [
  {
    selector: "MemberExpression[object.name='navigator'][property.name='clipboard']",
    message: clipboardMessage,
  },
  {
    selector:
      "ImportDeclaration[source.value='@keboola/design'] ImportSpecifier[imported.name='copyToClipboard']",
    message: clipboardMessage,
  },
]
const nativeElementFiles = Object.keys(baseline.native_elements)

const uxExemptions = JSON.parse(
  readFileSync(join(import.meta.dirname, 'ux-exemptions.json'), 'utf8'),
)
const pluralExemptFiles = Object.keys(uxExemptions.plurals ?? {}).map((file) => `src/${file}`)
const rawErrorToast = {
  selector:
    ":matches(CallExpression[callee.name='toast'], CallExpression[callee.object.name='toast']) MemberExpression[property.name='message']:matches([object.name=/^(e|err|error)$/], [object.property.name='error'])",
  message:
    'A toast shows humanError(error) from web/src/api/errorMessages, never error.message: an API error message can be raw JSON or "HTTP 500" (docs/ux-principles/mutation-feedback.md).',
}

const numberExemptFiles = Object.keys(uxExemptions.numbers ?? {}).map((file) => `src/${file}`)
const readableErrorExemptFiles = Object.keys(uxExemptions['errors-are-readable'] ?? {}).map(
  (file) => `src/${file}`,
)

const MOTION_LIBRARIES = ['thinking-orbs', 'voice-glow'].map((name) => ({
  name,
  message:
    'Motion goes through web/src/patterns/motion (AiBeam, ThinkingOrb, VoiceGlow, useAvatarLife): tokens, reduced motion and the new-look gate live there (D54).',
}))

const TOAST_LIBRARIES = [
  {
    name: '@keboola/design',
    importNames: ['toast', 'Toaster', 'useNotification'],
    message:
      'Toasts go through `toast` from web/src/patterns/toast; the one Toaster is mounted by the shell (#3333).',
  },
  {
    name: 'sonner',
    message:
      'Toasts go through `toast` from web/src/patterns/toast; the one Toaster is mounted by the shell (#3333).',
  },
]

const SEARCH_SERIALIZERS = {
  name: '@tanstack/react-router',
  importNames: [
    'defaultParseSearch',
    'defaultStringifySearch',
    'parseSearchWith',
    'stringifySearchWith',
  ],
  message:
    'Search strings go through `parseSearch` / `stringifySearch` from web/src/searchParams, which keep a typed value such as ?q=2025 as text (TEAG-1469).',
}

const MARKDOWN_LIBRARY = {
  name: '@keboola/design',
  importNames: ['Markdown'],
  message:
    'Markdown goes through `Markdown` from web/src/patterns/markdown, which keeps images to this origin (TEAG-896).',
}

export default defineConfig([
  {
    ignores: [
      'node_modules/',
      'gates/output/',
      'storybook-static/',
      'src/routeTree.gen.ts',
      'src/api/schema.d.ts',
      'src/api/chatFrames.d.ts',
    ],
  },
  js.configs.recommended,
  ...tseslint.configs.recommended,
  ...oxlint.buildFromOxlintConfigFile(join(import.meta.dirname, '.oxlintrc.json')),
  {
    files: ['**/*.{ts,tsx}'],
    plugins: { 'react-hooks': reactHooks },
    languageOptions: { globals: { ...globals.browser, ...globals.node } },
    rules: {
      'react-hooks/rules-of-hooks': 'error',
      'react-hooks/exhaustive-deps': 'error',
    },
  },
  {
    files: ['src/**/*.{ts,tsx}'],
    ignores: ['src/patterns/toast.tsx', 'src/test-setup.ts'],
    rules: {
      '@typescript-eslint/no-restricted-imports': [
        'error',
        {
          paths: [...TOAST_LIBRARIES, MARKDOWN_LIBRARY, ...MOTION_LIBRARIES, SEARCH_SERIALIZERS],
        },
      ],
      'no-restricted-properties': [
        'error',
        {
          object: 'window',
          property: 'appToast',
          message:
            'window.appToast is the Jinja pages’ toast; React code uses `toast` from web/src/patterns/toast (#3333).',
        },
        {
          object: 'vi',
          property: 'waitFor',
          message:
            'vi.waitFor gives up after 1 s, which a loaded CI runner exceeds; use waitFor from @testing-library/react, which waits the asyncUtilTimeout set in src/test-setup.ts.',
        },
        {
          object: 'vi',
          property: 'waitUntil',
          message:
            'vi.waitUntil gives up after 1 s, which a loaded CI runner exceeds; use waitFor from @testing-library/react, which waits the asyncUtilTimeout set in src/test-setup.ts.',
        },
      ],
    },
  },
  {
    files: ['src/patterns/motion/**/*.{ts,tsx}'],
    rules: {
      '@typescript-eslint/no-restricted-imports': [
        'error',
        { paths: [...TOAST_LIBRARIES, MARKDOWN_LIBRARY, SEARCH_SERIALIZERS] },
      ],
    },
  },
  {
    files: ['src/searchParams.ts'],
    rules: {
      '@typescript-eslint/no-restricted-imports': [
        'error',
        { paths: [...TOAST_LIBRARIES, MARKDOWN_LIBRARY, ...MOTION_LIBRARIES] },
      ],
    },
  },
  {
    files: ['src/patterns/toast.tsx'],
    rules: {
      '@typescript-eslint/no-restricted-imports': [
        'error',
        { paths: [MARKDOWN_LIBRARY, ...MOTION_LIBRARIES, SEARCH_SERIALIZERS] },
      ],
    },
  },
  {
    files: ['src/patterns/markdown.tsx'],
    rules: {
      '@typescript-eslint/no-restricted-imports': [
        'error',
        { paths: [...TOAST_LIBRARIES, ...MOTION_LIBRARIES, SEARCH_SERIALIZERS] },
      ],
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
      'agnes/button-variant': 'error',
    },
  },
  {
    files: ['src/patterns/ProseView.tsx'],
    rules: { 'no-restricted-syntax': 'off' },
  },
  {
    files: ['src/patterns/Note.tsx'],
    plugins: { agnes },
    rules: { 'agnes/button-variant': 'off' },
  },
  {
    files: ['src/routes/**/*.tsx', 'src/features/**/*.tsx'],
    ignores: ['**/*.test.tsx', '**/*.stories.tsx'],
    plugins: { agnes },
    rules: { 'agnes/no-loading-text': 'error' },
  },
  {
    files: ['src/routes/**/*.{ts,tsx}', 'src/features/**/*.{ts,tsx}'],
    ignores: ['**/*.test.{ts,tsx}', '**/*.stories.{ts,tsx}'],
    plugins: { agnes },
    rules: { 'agnes/no-raw-route-search': 'error' },
  },
  {
    files: ['src/routes/**/*.{ts,tsx}', 'src/features/**/*.{ts,tsx}'],
    ignores: ['**/*.test.{ts,tsx}', ...nativeElementFiles],
    rules: {
      'no-restricted-syntax': [
        'error',
        innerHtml,
        ...nativeElements,
        ...pageCss,
        ...clipboard,
        rawErrorToast,
      ],
    },
  },
  {
    files: nativeElementFiles,
    rules: {
      'no-restricted-syntax': ['error', innerHtml, ...pageCss, ...clipboard, rawErrorToast],
    },
  },
  {
    files: ['src/features/artifact-sheet/engine.tsx'],
    rules: {
      'no-restricted-syntax': ['error', innerHtml, ...nativeElements, ...clipboard, rawErrorToast],
    },
  },
  {
    files: ['src/**/*.{ts,tsx}'],
    ignores: [
      'src/patterns/**',
      'src/routes/**',
      'src/features/**',
      '**/*.test.{ts,tsx}',
      '**/*.stories.tsx',
    ],
    rules: { 'no-restricted-syntax': ['error', ...clipboard] },
  },
  {
    files: ['src/**/*.{ts,tsx}'],
    ignores: ['**/*.test.{ts,tsx}', '**/*.stories.tsx', ...pluralExemptFiles],
    plugins: { agnes },
    rules: { 'agnes/no-manual-plural': 'error' },
  },
  {
    files: ['src/{routes,features}/**/*.tsx'],
    ignores: ['**/*.test.tsx', '**/*.stories.tsx', ...readableErrorExemptFiles],
    plugins: { agnes },
    rules: { 'agnes/no-raw-error-text': 'error' },
  },
  {
    files: ['src/{routes,features,chrome,api}/**/*.{ts,tsx}'],
    ignores: ['**/*.test.{ts,tsx}', '**/*.stories.tsx', ...numberExemptFiles],
    plugins: { agnes },
    rules: { 'agnes/no-raw-number-format': 'error' },
  },
  {
    files: ['src/**/*.{ts,tsx}'],
    ignores: [
      'src/api/sessionExpiry.ts',
      'src/test-setup.ts',
      '**/*.test.{ts,tsx}',
      '**/testing/**',
      '**/testSupport.tsx',
    ],
    rules: {
      'no-restricted-globals': [
        'error',
        {
          name: 'fetch',
          message:
            'Call `sessionFetch` from web/src/api/sessionExpiry (or the API client): a 401 then sends the reader to sign in instead of failing in place (TEAG-1141).',
        },
      ],
    },
  },
])

export interface Kept {
  name: string
  input: string
  output: string
  verbatim?: string[]
}

export const KEPT: Kept[] = [
  {
    name: 'front matter and a page break are kept as written',
    input: '---\ntitle: T\nagnes:\n  mode: slides\n---\n\n# Hi\n\ntext\n\n---\n\nnext\n',
    output: '---\ntitle: T\nagnes:\n  mode: slides\n---\n\n# Hi\n\ntext\n\n---\n\nnext\n',
    verbatim: ['---\ntitle: T\nagnes:\n  mode: slides\n---\n\n'],
  },
  {
    name: 'a slides document with one page',
    input: '---\nagnes:\n  mode: slides\n---\n\n# Only\n',
    output: '---\nagnes:\n  mode: slides\n---\n\n# Only\n',
    verbatim: ['---\nagnes:\n  mode: slides\n---\n\n'],
  },
  {
    name: 'a table keeps its alignment and an escaped pipe',
    input: '| a | b | c |\n| :-- | :-: | --: |\n| 1 | x \\| y | 3 |\n',
    output: '| a   | b      | c   |\n| :--- | :------: | ---: |\n| 1   | x \\| y | 3   |\n',
  },
  {
    name: 'a soft break inside a numbered item is not indented further',
    input: '1. item\n   more\n',
    output: '1. item\nmore\n',
  },
  {
    name: 'a soft break inside a two-digit numbered item is not indented further',
    input: '10. item\n    more\n',
    output: '10. item\nmore\n',
  },
  {
    name: 'a soft break inside a parenthesis-numbered item is not indented further',
    input: '1) item\n   more\n',
    output: '1. item\nmore\n',
  },
  {
    name: 'a soft break inside a later numbered item is not indented further',
    input: '1. a\n2. b\n   more\n',
    output: '1. a\n2. b\nmore\n',
  },
  {
    name: 'a second paragraph in a two-digit numbered item stays put',
    input: '10. item\n\n    para two\n',
    output: '10. item\n\n    para two\n',
  },
  {
    name: 'a code block in a numbered item keeps its first column',
    input: '1. a\n   ```\n   code\n   ```\n',
    output: '1. a\n   ```\n   code\n   ```\n',
  },
  {
    name: 'a block quote in a numbered item stays put',
    input: '1. a\n   > q\n   > r\n',
    output: '1. a\n   > q\n   > r\n',
  },
  {
    name: 'a soft break in a bullet nested in a numbered item is not indented further',
    input: '1. a\n   - b\n     c\n',
    output: '1. a\n   - b\n   c\n',
  },
  {
    name: 'a soft break in a numbered item nested in a numbered item is not indented further',
    input: '1. a\n   1. b\n      c\n',
    output: '1. a\n   1. b\n   c\n',
  },
  {
    name: 'a soft break in a numbered item nested in a bullet is not indented further',
    input: '- a\n  1. b\n     c\n',
    output: '- a\n  1. b\n  c\n',
  },
  {
    name: 'a code block in a numbered item keeps the columns a tab and spaces put before its text',
    input: '1. a\n   ```\n\t  code\n   ```\n',
    output: '1. a\n   ```\n      code\n   ```\n',
  },
  {
    name: 'a code block in a numbered item with two spaces after the marker keeps its text',
    input: '1.  a\n    ```\n    code\n    ```\n',
    output: '1. a\n   ```\n   code\n   ```\n',
  },
  {
    name: 'a code block in a numbered item with a tab after the marker keeps its text',
    input: '1.\t a\n     ```\n     code\n     ```\n',
    output: '1. a\n   ```\n   code\n   ```\n',
  },
  {
    name: 'code in a numbered item nested four columns deep keeps its text',
    input: '1. parent\n    1. child\n\n       ```\n         x\n       ```\n',
    output: '1. parent\n   1. child\n      ```\n        x\n      ```\n',
  },
  {
    name: 'code in a numbered item nested by a tab keeps its text',
    input: '1. parent\n\t1. child\n\n\t   ```\n\t     x\n\t   ```\n',
    output: '1. parent\n   1. child\n      ```\n        x\n      ```\n',
  },
  {
    name: 'code in a nested numbered item under wide marker padding keeps its text',
    input: '1.   parent\n     1.  child\n\n         ```\n           x\n         ```\n',
    output: '1. parent\n   1. child\n      ```\n        x\n      ```\n',
  },
  {
    name: 'a tab inside the code of a numbered item is kept',
    input: '1. a\n\n   ```\n   \tx\n   ```\n',
    output: '1. a\n   ```\n   \tx\n   ```\n',
  },
  {
    name: 'a tab cut by the item indentation leaves spaces and keeps later tabs',
    input: '1. a\n\n   ```\n\t\tx\n   ```\n',
    output: '1. a\n   ```\n    \tx\n   ```\n',
  },
  {
    name: 'a list-looking line in a backtick fence of a numbered item stays code',
    input: '1. item\n   ```\n   1. command\n   ```\n',
    output: '1. item\n   ```\n   1. command\n   ```\n',
  },
  {
    name: 'a list-looking line in a tilde fence of a numbered item stays code',
    input: '1. item\n   ~~~\n   1. command\n   ~~~\n',
    output: '1. item\n   ```\n   1. command\n   ```\n',
  },
  {
    name: 'a parenthesis list-looking line in a fence of a numbered item stays code',
    input: '1. item\n   ```\n   1) command\n   ```\n',
    output: '1. item\n   ```\n   1) command\n   ```\n',
  },
  {
    name: 'a bullet-looking line in a fence of a numbered item stays code',
    input: '1. item\n   ```\n   - x\n   ```\n',
    output: '1. item\n   ```\n   - x\n   ```\n',
  },
  {
    name: 'an indented-code line starting with a fence does not hide the next item',
    input: '1. first\n       ```\n10. second\n    more\n',
    output: '1. first\n   ```\n   \n   ```\n2. second\nmore\n',
  },
  {
    name: 'a private-use character in a numbered item is kept',
    input: '1. a\uE0AFb\n',
    output: '1. a\uE0AFb\n',
  },
  {
    name: 'task lists keep their state',
    input: '- [ ] one\n- [x] two\n',
    output: '- [ ] one\n- [x] two\n',
  },
  {
    name: 'a mermaid fence is kept byte for byte',
    input: 'intro\n\n```mermaid\ngraph TD\n  A-->B\n```\n\nafter\n',
    output: 'intro\n\n```mermaid\ngraph TD\n  A-->B\n```\n\nafter\n',
    verbatim: ['```mermaid\ngraph TD\n  A-->B\n```\n'],
  },
  {
    name: 'a tilde mermaid fence is kept byte for byte',
    input: '~~~mermaid\nA-->B\n~~~\n',
    output: '~~~mermaid\nA-->B\n~~~\n',
    verbatim: ['~~~mermaid\nA-->B\n~~~\n'],
  },
  {
    name: 'a raw HTML block is kept byte for byte',
    input: 'intro\n\n<div class="x">\n  <b>hi</b>\n</div>\n\nafter\n',
    output: 'intro\n\n<div class="x">\n  <b>hi</b>\n</div>\n\nafter\n',
    verbatim: ['<div class="x">\n  <b>hi</b>\n</div>\n'],
  },
  {
    name: 'an HTML comment is kept byte for byte',
    input: '<!-- note -->\n\ntext\n',
    output: '<!-- note -->\n\ntext\n',
    verbatim: ['<!-- note -->\n'],
  },
  {
    name: 'headings four to six stay headings',
    input: '#### h4\n\n##### h5\n\n###### h6\n',
    output: '#### h4\n\n##### h5\n\n###### h6\n',
  },
  {
    name: 'a reference link becomes an inline link with its title',
    input: 'See [a][1].\n\n[1]: https://x.test "T"\n',
    output: 'See [a](https://x.test "T").\n',
  },
  {
    name: 'an image title is kept',
    input: '![alt](https://x.test/a.png "Title")\n',
    output: '![alt](https://x.test/a.png "Title")\n',
  },
  {
    name: 'a pasted image stays inside the document',
    input: '![x](data:image/png;base64,iVBORw0KGgo=)\n',
    output: '![x](data:image/png;base64,iVBORw0KGgo=)\n',
  },
  {
    name: 'HTML written inside code is plain text',
    input: '```html\n<div>x</div>\n```\n\n`<b>`\n',
    output: '```html\n<div>x</div>\n```\n\n`<b>`\n',
  },
  {
    name: 'a hard line break is kept',
    input: 'a  \nb\n',
    output: 'a  \nb\n',
  },
  {
    name: 'HTML inside a code span with several backticks is plain text',
    input: '``a <b> ` c`` end\n',
    output: '``a <b> ` c`` end\n',
  },
  {
    name: 'an ampersand is written plainly',
    input: 'Fish & chips R&D &amp; x\n\n`a &amp; b` and &amp;copy; and a < b <3\n',
    output: 'Fish & chips R&D & x\n\n`a &amp; b` and &amp;copy; and a < b <3\n',
  },
  {
    name: 'underscores inside words are written plainly',
    input: 'Use snake_case here and \\_this\\_ stays\n',
    output: 'Use snake_case here and \\_this\\_ stays\n',
  },
  {
    name: 'other rule styles become a divider',
    input: 'a\n\n***\n\nb\n',
    output: 'a\n\n---\n\nb\n',
  },
  {
    name: 'a nested list keeps its numbering',
    input: '1. a\n2. b\n   - c\n3. d\n',
    output: '1. a\n2. b\n   - c\n3. d\n',
  },
  {
    name: 'inline formulas are kept as written, delimiters included',
    input: 'Energy $E=mc^2$ and \\(x^2\\) here\n',
    output: 'Energy $E=mc^2$ and \\(x^2\\) here\n',
    verbatim: ['$E=mc^2$', '\\(x^2\\)'],
  },
  {
    name: 'a display formula over several lines is kept as written',
    input: 'before\n\n$$\na+b\n$$\n\nafter\n',
    output: 'before\n\n$$\na+b\n$$\n\nafter\n',
    verbatim: ['$$\na+b\n$$'],
  },
  {
    name: 'a bracket display formula is kept as written',
    input: '\\[x^2 + y^2\\]\n',
    output: '\\[x^2 + y^2\\]\n',
    verbatim: ['\\[x^2 + y^2\\]'],
  },
  {
    name: 'prose tidying never changes the TeX inside a formula',
    input: 'Use $a\\_b$ and $x &amp; y$ and snake\\_case\n',
    output: 'Use $a\\_b$ and $x &amp; y$ and snake_case\n',
    verbatim: ['$a\\_b$', '$x &amp; y$'],
  },
  {
    name: 'angle brackets inside a formula are accepted',
    input: 'Sizes $a<b$ and $a<b>c$ hold\n',
    output: 'Sizes $a<b$ and $a<b>c$ hold\n',
    verbatim: ['$a<b>c$'],
  },
  {
    name: 'currency stays text',
    input: 'It costs $5 and $10 today\n',
    output: 'It costs $5 and $10 today\n',
  },
  {
    name: 'a formula in a heading and a quote',
    input: '# Energy $E=mc^2$\n\n> quote $x^2$\n',
    output: '# Energy $E=mc^2$\n\n> quote $x^2$\n',
  },
  {
    name: 'an escaped dollar pair stays text',
    input: 'Price \\$x\\$ ok\n',
    output: 'Price \\$x\\$ ok\n',
  },
  {
    name: 'a fenced block keeps a formula and a shell variable as written',
    input:
      '```\n$a$\n```\n\n```latex\n$E=mc^2$\n```\n\n```sh\necho $HOME/${USER}\n```\n\n```\n$$\nx\n$$\n```\n',
    output:
      '```\n$a$\n```\n\n```latex\n$E=mc^2$\n```\n\n```sh\necho $HOME/${USER}\n```\n\n```\n$$\nx\n$$\n```\n',
  },
  {
    name: 'a formula inside bold, italic, strikethrough and a link keeps its marks',
    input:
      '**a $x$ b**\n\n*a $x$*\n\n~~a $x$ b~~\n\n[a $x$](http://u.test)\n\na $x$ **b $y$ c** d\n\n**$x$**\n\n[$x$](http://e.test)\n',
    output:
      '**a $x$ b**\n\n*a $x$*\n\n~~a $x$ b~~\n\n[a $x$](http://u.test)\n\na $x$ **b $y$ c** d\n\n**$x$**\n\n[$x$](http://e.test)\n',
  },
  {
    name: 'a formula before a digit inside emphasis and a link is still a formula',
    input: '**$x$ 1**\n\n*$x$ 2*\n\n[$x$ 3](http://u.test)\n',
    output: '**$x$ 1**\n\n*$x$ 2*\n\n[$x$ 3](http://u.test)\n',
  },
  {
    name: 'a formula wins over emphasis marks inside it',
    input: 'x *$a*b$* y\n',
    output: 'x *$a*b$* y\n',
  },
  {
    name: 'a display formula keeps its inner and delimiter indentation',
    input: '$$\n  a\\_b\n  $$\n\n  $$\n  x\n  $$\n',
    output: '$$\n  a\\_b\n  $$\n\n  $$\n  x\n  $$\n',
    verbatim: ['$$\n  a\\_b\n  $$'],
  },
  {
    name: 'a display formula directly followed by a line of text',
    input: '$$\na<b>c\n$$\n2\n\n$$\na\\_b\n$$\n3\n',
    output: '$$\na<b>c\n$$\n\n2\n\n$$\na\\_b\n$$\n\n3\n',
  },
  {
    name: 'a bracket display formula alone in a paragraph or a quote',
    input: '\\[x\\]\n\n> \\[y\\]\n\n\\[\n- z\n\\]\n',
    output: '\\[x\\]\n\n> \\[y\\]\n\n\\[\n- z\n\\]\n',
  },
  {
    name: 'a display formula inside a bullet item keeps its own indentation',
    input: '- item\n\n  $$\n  x\n  $$\n- $$\n    y\n  $$\n',
    output: '- item\n\n  $$\n  x\n  $$\n- $$\n    y\n  $$\n',
  },
  {
    name: 'text that looks like the editor placeholders stays text next to a formula',
    input: '$x$\n\n⁂0⁂\n\n⁂ ⁑ ⁎ ⁕ $x$\n\n⁂ ⁑ ⁎ ⁕ $a<b>c$\n\nLiteral 0 end\n\n$x$  0 \n',
    output: '$x$\n\n⁂0⁂\n\n⁂ ⁑ ⁎ ⁕ $x$\n\n⁂ ⁑ ⁎ ⁕ $a<b>c$\n\nLiteral 0 end\n\n$x$  0 \n',
  },
  {
    name: 'text without formulas that looks like placeholders, code and prices is untouched',
    input:
      '⁂ ⁑ ⁎ ⁕ plain\n\n⁂abcdefghijkl0⁂\n\nLiteral 0  0 \n\nRun `echo $HOME/${USER}` now\n\nPrice $5 and $10\n',
    output:
      '⁂ ⁑ ⁎ ⁕ plain\n\n⁂abcdefghijkl0⁂\n\nLiteral 0  0 \n\nRun `echo $HOME/${USER}` now\n\nPrice $5 and $10\n',
  },
  {
    name: 'a link whose address ends in dollars that are not a formula is written as before',
    input: 'http://e.test/$x$\n',
    output: '[http://e.test/$x$](http://e.test/$x$)\n',
  },
  {
    name: 'a reference link whose label holds an uppercase formula stays a link',
    input: '[$X$]: https://example.com\n\n[$X$]\n',
    output: '[$X$](https://example.com)\n',
  },
  {
    name: 'a reference link whose label holds a formula stays a link',
    input: '[$x$]: https://example.com\n\n[$x$]\n',
    output: '[$x$](https://example.com)\n',
  },
  {
    name: 'an escaped backslash before an escaped dollar stays text',
    input: '\\\\\\$x$\n',
    output: '\\\\\\$x\\$\n',
  },
  {
    name: 'a link to the homepage is kept as written',
    input: 'See [the start](agnes-page:home) now.\n',
    output: 'See [the start](agnes-page:home) now.\n',
  },
  {
    name: 'a link to a page is kept as written',
    input: 'See [Methods](agnes-page:ap_0123456789abcdef0123456789abcdef) now.\n',
    output: 'See [Methods](agnes-page:ap_0123456789abcdef0123456789abcdef) now.\n',
  },
  {
    name: 'page links next to a formula, emphasis and a web link are kept as written',
    input:
      '[**a**](agnes-page:home) and $x$ and [b](agnes-page:ap_0123456789abcdef0123456789abcdef) and [c](https://example.com)\n',
    output:
      '[**a**](agnes-page:home) and $x$ and [b](agnes-page:ap_0123456789abcdef0123456789abcdef) and [c](https://example.com)\n',
  },
  {
    name: 'a page link in a list item is kept as written',
    input: '- [a](agnes-page:home)\n- [b](agnes-page:ap_0123456789abcdef0123456789abcdef)\n',
    output: '- [a](agnes-page:home)\n- [b](agnes-page:ap_0123456789abcdef0123456789abcdef)\n',
  },
  {
    name: 'a page link in a code span is kept as text',
    input: 'Write `[a](agnes-page:home)` here.\n',
    output: 'Write `[a](agnes-page:home)` here.\n',
  },
  {
    name: 'an empty document stays empty',
    input: '',
    output: '',
  },
]

export const REFUSED: { name: string; input: string }[] = [
  { name: 'inline HTML', input: 'a <b>x</b> b\n' },
  { name: 'HTML after a code span with more backticks', input: '``a`b`` then <b>x</b>\n' },
  { name: 'HTML after a multi-line code span', input: '`a\nb` then <i>x</i>\n' },
  { name: 'a line break tag', input: 'a<br>b\n' },
  { name: 'a named character code', input: 'caf&eacute;\n' },
  { name: 'a footnote', input: 'x[^1]\n\n[^1]: note\n' },
  { name: 'HTML inside a list', input: '- a\n\n  <div>x</div>\n' },
  { name: 'HTML inside a quote', input: '> <div>x</div>\n' },
]

export interface Mode {
  name: string
  input: string
  to: 'document' | 'slides'
  output: string | null
}

export const MODES: Mode[] = [
  {
    name: 'adds the header when there is none',
    input: '',
    to: 'slides',
    output: '---\nagnes:\n  mode: slides\n---\n\n',
  },
  {
    name: 'removes a header that only held the mode',
    input: '---\nagnes:\n  mode: slides\n---\n\n',
    to: 'document',
    output: '',
  },
  {
    name: 'adds the key beside other keys',
    input: '---\ntitle: T\n---\n\n',
    to: 'slides',
    output: '---\ntitle: T\nagnes:\n  mode: slides\n---\n\n',
  },
  {
    name: 'changes the value inside a block',
    input: '---\nagnes:\n  mode: slides\n  other: 1\ntitle: T\n---\n\n',
    to: 'document',
    output: '---\nagnes:\n  mode: document\n  other: 1\ntitle: T\n---\n\n',
  },
  {
    name: 'adds the mode to an existing block',
    input: '---\nagnes:\n  other: 1\n---\n\n',
    to: 'slides',
    output: '---\nagnes:\n  mode: slides\n  other: 1\n---\n\n',
  },
  {
    name: 'rewrites a one-line form',
    input: '---\nagnes: {mode: slides}\n---\n\n',
    to: 'document',
    output: '---\nagnes: {mode: document}\n---\n\n',
  },
  {
    name: 'leaves a nested mode alone and adds the real one',
    input: '---\nagnes:\n  other:\n    mode: slides\n---\n\n',
    to: 'slides',
    output: '---\nagnes:\n  mode: slides\n  other:\n    mode: slides\n---\n\n',
  },
  {
    name: 'adds the mode to a one-line form with other keys',
    input: '---\nagnes: {other: 1}\n---\n\n',
    to: 'slides',
    output: '---\nagnes: {other: 1, mode: slides}\n---\n\n',
  },
  {
    name: 'refuses a form it cannot edit safely',
    input: '---\nagnes: &a\n  mode: slides\n---\n\n',
    to: 'document',
    output: null,
  },
]

export interface MathCase {
  name: string
  source: string
  inline: string[]
  display: string[]
}

export const MATH_CORPUS: MathCase[] = [
  { name: 'currency_pair', source: 'It costs $5 and $10 today', inline: [], display: [] },
  {
    name: 'emphasis_marks_inside_math',
    source: 'Value $a*b*c$ here',
    inline: ['a*b*c'],
    display: [],
  },
  { name: 'code_span', source: 'Use `$x$` literally', inline: [], display: [] },
  { name: 'escaped_dollar', source: 'Price \\$x$ ok', inline: [], display: [] },
  { name: 'digit_after_closing', source: 'Tag $x$2 stays', inline: [], display: [] },
  { name: 'paren_delimiters', source: 'Square \\(x^2\\) now', inline: ['x^2'], display: [] },
  { name: 'bracket_delimiters', source: '\\[x^2 + y^2\\]', inline: [], display: ['x^2 + y^2'] },
  { name: 'multiline_display', source: '$$\na+b\n$$', inline: [], display: ['a+b'] },
  { name: 'heading', source: '# Energy $E=mc^2$', inline: ['E=mc^2'], display: [] },
  { name: 'list_item', source: '- item $a_1$ and $a_2$', inline: ['a_1', 'a_2'], display: [] },
  { name: 'blockquote', source: '> quote $x^2$', inline: ['x^2'], display: [] },
  { name: 'link_label', source: '[$x$](https://example.com)', inline: ['x'], display: [] },
  { name: 'unclosed_delimiter', source: 'open $x and no close', inline: [], display: [] },
  { name: 'angle_bracket_inside', source: 'Sizes $a<b$ hold', inline: ['a<b'], display: [] },
  {
    name: 'table_cell_with_mid',
    source: '| m |\n| --- |\n| $a\\mid b$ |',
    inline: ['a\\mid b'],
    display: [],
  },
  {
    name: 'angle_brackets_both_sides',
    source: 'Sizes $a<b>c$ hold',
    inline: ['a<b>c'],
    display: [],
  },
  {
    name: 'display_dollars_inside_paragraph',
    source: 'Intro $$x^2$$ outro',
    inline: [],
    display: ['x^2'],
  },
  {
    name: 'display_brackets_inside_paragraph',
    source: 'Intro \\[x^2\\] outro',
    inline: [],
    display: ['x^2'],
  },
  {
    name: 'multiline_bracket_display_with_list_like_lines',
    source: '\\[\n- x\n\\]',
    inline: [],
    display: ['- x'],
  },
  {
    name: 'image_alt_keeps_formula_source',
    source: '![formula $x$](a.png)',
    inline: [],
    display: [],
  },
  { name: 'heading_formula_slug', source: '# $x$\n\n[Jump](#x)', inline: ['x'], display: [] },
  {
    name: 'bracket_block_does_not_swallow_sibling_list_item',
    source: '- \\[\n  x\n- y\n  \\]',
    inline: [],
    display: [],
  },
  {
    name: 'bracket_block_does_not_swallow_outdented_heading',
    source: '- \\[\n  x\n# Outside\n\\]',
    inline: [],
    display: [],
  },
  {
    name: 'formula_first_paragraph_ending_in_digit',
    source: '$x$ costs 5',
    inline: ['x'],
    display: [],
  },
  { name: 'digit_before_opening_dollar', source: 'costs 5$x$', inline: [], display: [] },
  { name: 'whitespace_only_parens', source: '\\( \\) and \\[ \\]', inline: [], display: [] },
  { name: 'unicode_digit_before_dollar', source: '\u2474$x$', inline: [], display: [] },
  { name: 'astral_digit_after_closing', source: '$x$\u{1D7D9}', inline: [], display: [] },
  {
    name: 'blank_lines_inside_display',
    source: '$$\na\n\n\nb\n$$',
    inline: [],
    display: [],
  },
]

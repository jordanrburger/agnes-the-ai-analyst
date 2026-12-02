import AgnesCore
import SwiftUI

struct CodeBlockView: View {
  let language: String?
  let content: String

  var body: some View {
    VStack(alignment: .leading, spacing: 0) {
      HStack(spacing: 8) {
        Text(AgentMarkdownParser.fenceLanguage(language)?.uppercased() ?? "")
          .font(.caption2.weight(.semibold).monospaced())
          .foregroundStyle(Paper.textMuted)
        Spacer()
        CopyButton(text: content, label: ChatText.copyCode)
      }
      .padding(.horizontal, 10)
      .padding(.top, 6)
      ScrollView(.horizontal, showsIndicators: false) {
        Text(SyntaxHighlighter.highlighted(content, language: AgentMarkdownParser.fenceLanguage(language)))
          .font(.system(.footnote, design: .monospaced))
          .foregroundStyle(Paper.text)
          .fixedSize(horizontal: true, vertical: true)
          .padding(.horizontal, 10)
          .padding(.bottom, 10)
          .padding(.top, 4)
      }
    }
    .frame(maxWidth: .infinity, alignment: .leading)
    .background(RoundedRectangle(cornerRadius: 8).fill(Paper.surfaceMuted))
    .overlay(RoundedRectangle(cornerRadius: 8).stroke(Paper.border))
  }
}

enum SyntaxHighlighter {
  enum Grammar: Equatable {
    case sql, python, javascript, json, shell, yaml
  }

  enum Token: Equatable {
    case plain, keyword, string, number, comment, key
  }

  static let maxLength = 20_000

  static let grammars: [String: Grammar] = [
    "sql": .sql, "snowflake": .sql, "sfsql": .sql, "python": .python, "py": .python, "js": .javascript,
    "javascript": .javascript, "jsx": .javascript, "ts": .javascript, "typescript": .javascript,
    "tsx": .javascript, "json": .json, "sh": .shell, "bash": .shell, "shell": .shell, "zsh": .shell,
    "yaml": .yaml, "yml": .yaml,
  ]

  static let keywords: [Grammar: Set<String>] = [
    .sql: [
      "select", "from", "where", "and", "or", "not", "in", "is", "null", "as", "join", "left", "right", "inner",
      "outer", "full", "cross", "on", "group", "by", "order", "having", "limit", "offset", "union", "all",
      "distinct", "case", "when", "then", "else", "end", "with", "insert", "into", "values", "update", "set",
      "delete", "create", "table", "view", "drop", "alter", "asc", "desc", "between", "like", "ilike", "exists",
      "over", "partition", "qualify", "true", "false", "cast", "interval", "using", "count", "sum", "avg", "min",
      "max",
    ],
    .python: [
      "def", "class", "return", "if", "elif", "else", "for", "while", "in", "not", "and", "or", "is", "import",
      "from", "as", "with", "try", "except", "finally", "raise", "lambda", "yield", "pass", "break", "continue",
      "None", "True", "False", "global", "nonlocal", "async", "await", "assert", "del",
    ],
    .javascript: [
      "const", "let", "var", "function", "return", "if", "else", "for", "while", "do", "switch", "case",
      "default", "break", "continue", "new", "class", "extends", "import", "export", "from", "as", "async",
      "await", "try", "catch", "finally", "throw", "typeof", "instanceof", "in", "of", "null", "undefined",
      "true", "false", "this", "interface", "type", "enum", "implements", "public", "private", "protected",
      "readonly", "void",
    ],
    .json: ["true", "false", "null"],
    .shell: [
      "if", "then", "else", "elif", "fi", "for", "in", "do", "done", "while", "case", "esac", "function",
      "return", "export", "local", "echo", "cd", "set", "unset",
    ],
    .yaml: ["true", "false", "null", "yes", "no", "on", "off"],
  ]

  static func grammar(for language: String?) -> Grammar? {
    language.flatMap { grammars[$0.lowercased()] }
  }

  static func tokens(_ source: String, grammar: Grammar) -> [(String, Token)] {
    let characters = Array(source)
    var result: [(String, Token)] = []
    var plain = ""
    var index = 0
    var lineStart = true

    func flush() {
      if !plain.isEmpty { result.append((plain, .plain)) }
      plain = ""
    }
    func emit(_ text: String, _ token: Token) {
      flush()
      result.append((text, token))
    }
    func take(while predicate: (Character) -> Bool) -> String {
      var out = ""
      while index < characters.count, predicate(characters[index]) {
        out.append(characters[index])
        index += 1
      }
      return out
    }
    func startsHere(_ text: String) -> Bool {
      let needle = Array(text)
      guard index + needle.count <= characters.count else { return false }
      return Array(characters[index..<(index + needle.count)]) == needle
    }

    while index < characters.count {
      let character = characters[index]
      if character == "\n" {
        plain.append(character)
        index += 1
        lineStart = true
        continue
      }
      let lineComment: String? =
        switch grammar {
        case .sql: "--"
        case .python, .shell, .yaml: "#"
        case .javascript: "//"
        case .json: nil
        }
      if let lineComment, startsHere(lineComment),
        grammar != .shell || index == 0 || characters[index - 1].isWhitespace
      {
        emit(take { $0 != "\n" }, .comment)
        continue
      }
      if grammar == .sql || grammar == .javascript, startsHere("/*") {
        var comment = "/*"
        index += 2
        while index < characters.count, !startsHere("*/") {
          comment.append(characters[index])
          index += 1
        }
        if startsHere("*/") {
          comment += "*/"
          index += 2
        }
        emit(comment, .comment)
        continue
      }
      if grammar == .yaml, lineStart, character != " ", character != "-",
        let colon = characters[index...].prefix(while: { $0 != "\n" }).firstIndex(of: ":"),
        colon + 1 >= characters.count || characters[colon + 1] == " " || characters[colon + 1] == "\n"
      {
        let key = String(characters[index..<colon])
        if !key.contains("#"), !key.contains("\"") || key.hasPrefix("\"") {
          emit(key, .key)
          index = colon
          lineStart = false
          continue
        }
      }
      if character == "\"" || character == "'" || (grammar == .javascript && character == "`") {
        let quote = character
        var literal = String(quote)
        index += 1
        while index < characters.count {
          let next = characters[index]
          literal.append(next)
          index += 1
          if next == "\\", index < characters.count {
            literal.append(characters[index])
            index += 1
            continue
          }
          if next == quote || (next == "\n" && quote != "`" && grammar != .python) { break }
        }
        var token: Token = .string
        if grammar == .json {
          var look = index
          while look < characters.count, characters[look] == " " { look += 1 }
          if look < characters.count, characters[look] == ":" { token = .key }
        }
        emit(literal, token)
        lineStart = false
        continue
      }
      if character.isNumber, index == 0 || !(characters[index - 1].isLetter || characters[index - 1] == "_") {
        emit(take { $0.isNumber || $0 == "." || $0 == "_" }, .number)
        lineStart = false
        continue
      }
      if character.isLetter || character == "_" || (grammar == .shell && character == "$") {
        let word = take { $0.isLetter || $0.isNumber || $0 == "_" || $0 == "$" }
        let lookup = grammar == .sql ? word.lowercased() : word
        if keywords[grammar]?.contains(lookup) == true { emit(word, .keyword) } else { plain += word }
        lineStart = false
        continue
      }
      if !character.isWhitespace { lineStart = false }
      plain.append(character)
      index += 1
    }
    flush()
    return result
  }

  static func highlighted(_ source: String, language: String?) -> AttributedString {
    guard let grammar = grammar(for: language), source.count <= maxLength else { return AttributedString(source) }
    var output = AttributedString()
    for (text, token) in tokens(source, grammar: grammar) {
      var piece = AttributedString(text)
      switch token {
      case .plain: break
      case .keyword: piece.foregroundColor = Paper.action
      case .string: piece.foregroundColor = Paper.successInk
      case .number: piece.foregroundColor = Paper.warnInk
      case .comment: piece.foregroundColor = Paper.textMuted
      case .key: piece.foregroundColor = Paper.infoInk
      }
      output += piece
    }
    return output
  }
}

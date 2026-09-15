import Foundation

/// `upload.kind`. An invalid kind is rejected by the CLI at parse time
/// (`bad_request reason=invalid_field`), so the picker never guesses silently:
/// it infers from the extension and lets the user change it.
public enum ChatUploadKind: String, CaseIterable, Sendable {
  case data
  case image
  case document

  public var title: String {
    switch self {
    case .data: "Data"
    case .image: "Image"
    case .document: "Document"
    }
  }

  public static func inferred(for url: URL) -> ChatUploadKind {
    switch url.pathExtension.lowercased() {
    case "csv", "tsv", "parquet", "xlsx", "xls", "json", "jsonl": .data
    case "png", "jpg", "jpeg", "gif", "webp", "heic", "tiff": .image
    default: .document
    }
  }
}

/// The server's upload body, decoded honestly: `table_name` is nullable and a
/// `nil` means the file was NOT registered as a table, whatever the hint says.
public struct ChatUploadResult: Equatable, Sendable {
  public let filename: String
  public let workspacePath: String
  public let tableName: String?
  public let hint: String
  public let kind: String

  public init(from result: JSONValue) {
    filename = result["filename"]?.stringValue ?? ""
    workspacePath = result["workspace_path"]?.stringValue ?? ""
    tableName = result["table_name"]?.stringValue
    hint = result["hint"]?.stringValue ?? ""
    kind = result["kind"]?.stringValue ?? ""
  }
}

public struct ChatAttachment: Identifiable, Equatable, Sendable {
  /// The upload's `op_id`.
  public let id: String
  public let result: ChatUploadResult

  public init(id: String, result: ChatUploadResult) {
    self.id = id
    self.result = result
  }

  /// What the chip says. A data file that was not registered says so, with the
  /// server's own hint — never "uploaded" as if a table appeared.
  public var summary: String {
    if result.kind == ChatUploadKind.data.rawValue {
      if let tableName = result.tableName {
        return "\(result.workspacePath) — registered as \(tableName)"
      }
      return "\(result.workspacePath) — not registered: \(result.hint)"
    }
    return result.workspacePath
  }

  /// The line the composer inserts; the user can edit it.
  public var referenceLine: String { "Attached: \(result.workspacePath)" }
}

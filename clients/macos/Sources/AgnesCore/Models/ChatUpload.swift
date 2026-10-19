import Foundation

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
  public let id: String
  public let result: ChatUploadResult

  public init(id: String, result: ChatUploadResult) {
    self.id = id
    self.result = result
  }

  public var summary: String {
    if result.kind == ChatUploadKind.data.rawValue {
      if let tableName = result.tableName {
        return "\(result.workspacePath) — registered as \(tableName)"
      }
      return "\(result.workspacePath) — not registered: \(result.hint)"
    }
    return result.workspacePath
  }

  public var referenceLine: String { "Attached: \(result.workspacePath)" }
}

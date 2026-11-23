import Foundation

public enum ActivityLabel {
  public static let thinking = "Thinking…"

  static let silentTools: Set<String> = [
    "AskUserQuestion", "remember", "remember_standing_instruction", "agnes_data_app_preview",
    "agnes_data_app_refresh", "agnes_data_app_close", "agnes_data_app_credentials",
  ]

  static let readinessTools: Set<String> = [
    "server_info", "whoami", "get_me", "crm_whoami", "linear_whoami", "gh_get_me", "github_get_me",
  ]

  static let toolLabels: [String: String] = [
    "Bash": "Running a command", "Read": "Reading a file", "Write": "Writing a file", "Edit": "Editing a file",
    "Glob": "Listing files", "remember": "Proposing a note", "Grep": "Searching files",
    "Task": "Handing part of this to a helper", "Agent": "Handing part of this to a helper",
    "WebSearch": "Searching the web", "WebFetch": "Fetching a page", "TodoWrite": "Planning steps",
    "EnterPlanMode": "Planning the approach", "ExitPlanMode": "Presenting a plan",
    "graph_search": "Looking through company knowledge", "graph_neighbors": "Following related topics",
    "graph_edges": "Following related topics", "graph_claims": "Reading the evidence",
    "fact_search": "Looking through company knowledge", "fact_neighbors": "Following related topics",
    "fact_edges": "Following related topics", "fact_claims": "Reading the evidence",
    "delegate_to_agent": "Handing this to another agent",
  ]

  static let stepPast: Set<String> = [
    "Reading", "Running", "Writing", "Editing", "Listing", "Proposing", "Searching", "Delegating", "Fetching",
    "Planning", "Entering", "Presenting", "Querying", "Sampling", "Copying", "Handing", "Buying", "Browsing",
    "Syncing", "Checking", "Creating", "Publishing", "Looking", "Following", "Updating", "Counting",
  ]

  static let stepLabels: [String: String] = [
    "query": "Looking up data", "catalog": "Checking which data is available",
    "schema": "Checking a table's columns", "describe": "Looking at sample rows",
    "get_schema": "Checking a table's columns", "server_info": "Checking that Agnes is ready",
    "whoami": "Checking your profile", "get_me": "Checking your profile",
    "wallet_discover": "Looking for paid services", "wallet_paid_fetch": "Buying with the company wallet",
    "paid_fetch": "Buying with the company wallet", "wallet_status": "Checking the spending budget",
    "get_semantic_schema": "Reading how the data is modeled",
    "validate_semantic_query": "Checking the query against definitions",
    "certified_query_get": "Reading a certified query", "certified_queries_list": "Listing certified queries",
    "artifact_query": "Reading data from an artifact", "artifact_share": "Sharing an artifact",
    "library_list": "Browsing the Library", "library_show": "Opening a Library item",
    "skills": "Checking available skills", "chat_skills": "Checking available skills",
    "skill_read": "Reading a skill", "monitoring_brief": "Checking what changed",
    "monitoring_findings": "Checking what changed", "crm_forecast": "Reading the CRM forecast",
    "crm_pipeline_summary": "Reading the sales pipeline", "hand_off_to_agent": "Handing this to another agent",
    "agent_ask": "Asking another agent", "report_cant_answer": "Noting a gap in the data",
    "flag_semantic_issue": "Flagging a definition problem", "effective_access": "Checking who can see this",
    "data_app_deploy": "Publishing a data app", "workflow_run": "Starting a workflow", "search": "Searching",
    "fetch": "Opening a page", "artifact_create": "Creating an artifact",
    "artifact_update": "Publishing a new version", "artifact_get": "Reading an artifact",
    "artifact_read": "Reading an artifact", "artifact_list": "Listing artifacts",
    "glossary_get": "Reading a glossary term", "get_semantic_context": "Reading metric definitions",
    "metrics_list": "Listing metrics", "metric_get": "Reading a metric definition",
    "knowledge_search": "Searching your team's knowledge", "collections_search": "Searching your documents",
    "crm_search_accounts": "Searching CRM accounts", "crm_search_opportunities": "Searching CRM opportunities",
    "crm_pipeline": "Reading the sales pipeline",
  ]

  static let toolVerbs: [String: String] = [
    "search": "Searching", "find": "Searching", "list": "Listing", "get": "Reading", "read": "Reading",
    "fetch": "Reading", "query": "Looking up", "create": "Creating", "update": "Updating", "delete": "Deleting",
    "remove": "Removing", "save": "Saving", "send": "Sending", "post": "Posting", "count": "Counting",
  ]

  static let subjectWords: [String: String] = ["me": "your profile", "my": "your"]

  public static func label(kind: String?, tool: String?) -> String {
    guard kind == "tool_input", let tool, !tool.isEmpty, plainToolName(tool) != "Bash", !isSilent(tool) else {
      return thinking
    }
    return present(tool) + "…"
  }

  public static func plainToolName(_ tool: String) -> String {
    guard tool.hasPrefix("mcp__"), let from = tool.index(tool.startIndex, offsetBy: 6, limitedBy: tool.endIndex),
      let range = tool.range(of: "__", range: from..<tool.endIndex)
    else { return tool }
    let rest = String(tool[range.upperBound...])
    return rest.isEmpty ? tool : rest
  }

  static func bareName(_ tool: String) -> String {
    tool.components(separatedBy: "__").last ?? tool
  }

  static func isSilent(_ tool: String) -> Bool {
    let bare = bareName(tool)
    return silentTools.contains(bare) || readinessTools.contains(bare)
  }

  public static func present(_ tool: String) -> String {
    if bareName(tool) == "glossary_search" { return "Checking your organization's glossary" }
    let bare = plainToolName(tool)
    if let fixed = stepLabels[bare] { return fixed }
    let label = toolLabel(tool)
    let verb = label.split(separator: " ").first.map(String.init) ?? ""
    if stepPast.contains(verb) { return label }
    if toolLabels[bare] != nil { return label }
    return verbLabel(bare) ?? "Using \(label)"
  }

  static func toolLabel(_ tool: String) -> String {
    let bare = plainToolName(tool)
    if bare == "Bash" { return "Running a command" }
    if let known = toolLabels[bare] { return known }
    let words = bare.split(whereSeparator: { $0 == "_" || $0 == "-" })
      .map { AnswerChartSpec.properWords[$0.lowercased()] ?? String($0) }
      .joined(separator: " ")
    guard let first = words.first else { return "tool" }
    return first.uppercased() + words.dropFirst()
  }

  static func verbLabel(_ bare: String) -> String? {
    let spaced = bare.replacingOccurrences(of: "([a-z])([A-Z])", with: "$1_$2", options: .regularExpression)
    let words = spaced.lowercased().split(whereSeparator: { $0 == "_" || $0 == "-" || $0.isWhitespace }).map(String.init)
    guard words.count <= 4, !words.contains(where: { $0.contains(where: \.isNumber) }) else { return nil }
    let last = words.count - 1
    var index: Int?
    if last > 0, words[last] != "query", toolVerbs[words[last]] != nil {
      index = last
    } else {
      index = words.indices.first { toolVerbs[words[$0]] != nil && (words[$0] != "query" || $0 == 0) }
    }
    guard let index, let verb = toolVerbs[words[index]] else { return nil }
    let rest = words.enumerated().filter { $0.offset != index }
      .map { AnswerChartSpec.properWords[$0.element] ?? subjectWords[$0.element] ?? $0.element }
      .joined(separator: " ")
    guard !rest.isEmpty else { return nil }
    return "\(verb) \(rest)"
  }
}

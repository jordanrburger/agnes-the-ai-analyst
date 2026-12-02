import Foundation
import SQLite3

enum BadgeGroup {
  static let identifier = "group.com.keboola.agnes.ios"
  static let fileName = "badges.sqlite"
}

struct BadgeKey: Hashable, Sendable {
  static let accountPrefix = "account:"

  let registrationID: String
  let generation: Int

  static func account(_ origin: String) -> BadgeKey {
    BadgeKey(registrationID: accountPrefix + origin, generation: 0)
  }

  var isAccountOnly: Bool { registrationID.hasPrefix(Self.accountPrefix) }
}

struct BadgeRow: Equatable, Sendable {
  let key: BadgeKey
  let account: String
  let count: Int?
  let asOf: Int64
  let tombstoned: Bool
}

enum BadgeApplyResult: Equatable, Sendable {
  case applied(total: Int)
  case stale(total: Int)
  case unknown
  case failed
}

struct BadgeSeed: Equatable, Sendable {
  let count: Int
  var asOf: Int64? = nil
}

protocol BadgeStoring: AnyObject, Sendable {
  func activate(_ key: BadgeKey, account: String, seed: BadgeSeed?, reactivate: Bool) -> Bool
  func tombstone(_ key: BadgeKey, account: String) -> Bool
  func tombstoneAll(except keep: Set<BadgeKey>) -> Bool
  func apply(_ key: BadgeKey, count: Int, asOf: Int64?) -> BadgeApplyResult
  func applyAccount(_ origin: String, count: Int, asOf: Int64?) -> BadgeApplyResult
  func activeRows() -> [BadgeRow]?
  func row(_ key: BadgeKey) -> BadgeRow?
}

extension BadgeStoring {
  func total() -> Int? {
    activeRows().map { rows in rows.reduce(0) { $0 + max(0, $1.count ?? 0) } }
  }
}

final class SQLiteBadgeStore: BadgeStoring {
  static let busyTimeoutMilliseconds: Int32 = 2000

  let path: String

  init?(directory: URL?) {
    guard let directory else { return nil }
    do {
      try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
    } catch {
      return nil
    }
    path = directory.appendingPathComponent(BadgeGroup.fileName).path
    guard let db = open() else { return nil }
    sqlite3_close(db)
  }

  static func appGroup(_ identifier: String = BadgeGroup.identifier) -> SQLiteBadgeStore? {
    SQLiteBadgeStore(
      directory: FileManager.default.containerURL(forSecurityApplicationGroupIdentifier: identifier))
  }

  private func open() -> OpaquePointer? {
    var db: OpaquePointer?
    let flags = SQLITE_OPEN_READWRITE | SQLITE_OPEN_CREATE | SQLITE_OPEN_NOMUTEX
    guard sqlite3_open_v2(path, &db, flags, nil) == SQLITE_OK, let db else {
      sqlite3_close(db)
      return nil
    }
    sqlite3_busy_timeout(db, Self.busyTimeoutMilliseconds)
    let setup = """
      PRAGMA journal_mode=WAL;
      CREATE TABLE IF NOT EXISTS badge_bindings (
        registration_id TEXT NOT NULL,
        generation INTEGER NOT NULL,
        account TEXT NOT NULL,
        count INTEGER,
        as_of INTEGER NOT NULL DEFAULT 0,
        tombstoned INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY (registration_id, generation)
      );
      """
    guard sqlite3_exec(db, setup, nil, nil, nil) == SQLITE_OK else {
      sqlite3_close(db)
      return nil
    }
    return db
  }

  private func transaction<T>(_ body: (OpaquePointer) -> T?) -> T? {
    guard let db = open() else { return nil }
    defer { sqlite3_close(db) }
    guard sqlite3_exec(db, "BEGIN IMMEDIATE", nil, nil, nil) == SQLITE_OK else { return nil }
    guard let result = body(db), sqlite3_exec(db, "COMMIT", nil, nil, nil) == SQLITE_OK else {
      sqlite3_exec(db, "ROLLBACK", nil, nil, nil)
      return nil
    }
    return result
  }

  private enum Value {
    case text(String)
    case int(Int64)
  }

  private static let transient = unsafeBitCast(-1, to: sqlite3_destructor_type.self)

  private func run(_ db: OpaquePointer, _ sql: String, _ values: [Value]) -> Bool {
    query(db, sql, values) { _ in } != nil
  }

  private func query<T>(
    _ db: OpaquePointer, _ sql: String, _ values: [Value], row: (OpaquePointer) -> T
  ) -> [T]? {
    var statement: OpaquePointer?
    guard sqlite3_prepare_v2(db, sql, -1, &statement, nil) == SQLITE_OK, let statement else { return nil }
    defer { sqlite3_finalize(statement) }
    for (index, value) in values.enumerated() {
      let position = Int32(index + 1)
      switch value {
      case .text(let text): sqlite3_bind_text(statement, position, text, -1, Self.transient)
      case .int(let number): sqlite3_bind_int64(statement, position, number)
      }
    }
    var rows: [T] = []
    while true {
      switch sqlite3_step(statement) {
      case SQLITE_ROW: rows.append(row(statement))
      case SQLITE_DONE: return rows
      default: return nil
      }
    }
  }

  private static let columns = "registration_id, generation, account, count, as_of, tombstoned"

  private static func decode(_ statement: OpaquePointer) -> BadgeRow {
    BadgeRow(
      key: BadgeKey(
        registrationID: String(cString: sqlite3_column_text(statement, 0)),
        generation: Int(sqlite3_column_int64(statement, 1))),
      account: String(cString: sqlite3_column_text(statement, 2)),
      count: sqlite3_column_type(statement, 3) == SQLITE_NULL ? nil : Int(sqlite3_column_int64(statement, 3)),
      asOf: sqlite3_column_int64(statement, 4),
      tombstoned: sqlite3_column_int64(statement, 5) != 0)
  }

  private func fetch(_ db: OpaquePointer, _ key: BadgeKey) -> BadgeRow?? {
    let sql = "SELECT \(Self.columns) FROM badge_bindings WHERE registration_id = ? AND generation = ?"
    return query(db, sql, [.text(key.registrationID), .int(Int64(key.generation))], row: Self.decode)
      .map(\.first)
  }

  private func activeTotal(_ db: OpaquePointer) -> Int? {
    let sql = "SELECT COALESCE(SUM(MAX(count, 0)), 0) FROM badge_bindings WHERE tombstoned = 0 AND count IS NOT NULL"
    return query(db, sql, []) { Int(sqlite3_column_int64($0, 0)) }?.first
  }

  func activate(_ key: BadgeKey, account: String, seed: BadgeSeed?, reactivate: Bool) -> Bool {
    transaction { db -> Bool? in
      let retire = """
        UPDATE badge_bindings SET tombstoned = 1
        WHERE account = ? AND NOT (registration_id = ? AND generation = ?)
          AND NOT (registration_id = ? AND generation = ?)
        """
      let insert =
        reactivate
        ? """
        INSERT INTO badge_bindings (registration_id, generation, account) VALUES (?, ?, ?)
        ON CONFLICT (registration_id, generation) DO UPDATE SET tombstoned = 0, account = excluded.account
        """
        : """
        INSERT OR IGNORE INTO badge_bindings (registration_id, generation, account) VALUES (?, ?, ?)
        """
      let id = Value.text(key.registrationID)
      let generation = Value.int(Int64(key.generation))
      let accountKey = BadgeKey.account(account)
      let accountID = Value.text(accountKey.registrationID)
      let accountGeneration = Value.int(Int64(accountKey.generation))
      guard let carriedRow = fetch(db, accountKey),
        run(db, retire, [.text(account), id, generation, accountID, accountGeneration]),
        run(db, insert, [id, generation, .text(account)]),
        let boundRow = fetch(db, key)
      else { return nil }
      guard let bound = boundRow, !bound.tombstoned else { return true }
      if let carried = carriedRow, !carried.tombstoned {
        if let count = carried.count {
          guard write(db, key, count: count, asOf: carried.asOf > 0 ? carried.asOf : nil) != nil else { return nil }
        }
        let retireAccount = "UPDATE badge_bindings SET tombstoned = 1 WHERE registration_id = ? AND generation = ?"
        guard run(db, retireAccount, [accountID, accountGeneration]) else { return nil }
      }
      guard let seed else { return true }
      return write(db, key, count: seed.count, asOf: seed.asOf) == nil ? nil : true
    } ?? false
  }

  func tombstone(_ key: BadgeKey, account: String) -> Bool {
    transaction { db -> Bool? in
      let sql = """
        INSERT INTO badge_bindings (registration_id, generation, account, tombstoned) VALUES (?, ?, ?, 1)
        ON CONFLICT (registration_id, generation) DO UPDATE SET tombstoned = 1
        """
      return run(db, sql, [.text(key.registrationID), .int(Int64(key.generation)), .text(account)]) ? true : nil
    } ?? false
  }

  func tombstoneAll(except keep: Set<BadgeKey>) -> Bool {
    transaction { db -> Bool? in
      let sql = "SELECT \(Self.columns) FROM badge_bindings WHERE tombstoned = 0"
      guard let rows = query(db, sql, [], row: Self.decode) else { return nil }
      let retire = "UPDATE badge_bindings SET tombstoned = 1 WHERE registration_id = ? AND generation = ?"
      for row in rows where !keep.contains(row.key) {
        guard run(db, retire, [.text(row.key.registrationID), .int(Int64(row.key.generation))]) else { return nil }
      }
      return true
    } ?? false
  }

  private func write(_ db: OpaquePointer, _ key: BadgeKey, count: Int, asOf: Int64?) -> BadgeApplyResult? {
    guard let found = fetch(db, key) else { return nil }
    guard let stored = found, !stored.tombstoned else { return .unknown }
    let newer: Bool
    if let asOf {
      newer = asOf > stored.asOf
    } else {
      newer = stored.asOf == 0
    }
    guard newer else { return activeTotal(db).map { .stale(total: $0) } }
    let sql = "UPDATE badge_bindings SET count = ?, as_of = ? WHERE registration_id = ? AND generation = ?"
    let values: [Value] = [
      .int(Int64(max(0, count))), .int(asOf ?? stored.asOf), .text(key.registrationID),
      .int(Int64(key.generation)),
    ]
    guard run(db, sql, values) else { return nil }
    return activeTotal(db).map { .applied(total: $0) }
  }

  func apply(_ key: BadgeKey, count: Int, asOf: Int64?) -> BadgeApplyResult {
    transaction { db in write(db, key, count: count, asOf: asOf) } ?? .failed
  }

  func applyAccount(_ origin: String, count: Int, asOf: Int64?) -> BadgeApplyResult {
    let key = BadgeKey.account(origin)
    return transaction { db -> BadgeApplyResult? in
      let bound = """
        SELECT COUNT(*) FROM badge_bindings
        WHERE account = ? AND tombstoned = 0 AND NOT (registration_id = ? AND generation = ?)
        """
      let id = Value.text(key.registrationID)
      let generation = Value.int(Int64(key.generation))
      guard let active = query(db, bound, [.text(origin), id, generation], row: { sqlite3_column_int64($0, 0) })?.first
      else { return nil }
      guard active == 0 else { return .unknown }
      let upsert = """
        INSERT INTO badge_bindings (registration_id, generation, account) VALUES (?, ?, ?)
        ON CONFLICT (registration_id, generation) DO UPDATE SET
          count = CASE WHEN tombstoned = 1 THEN NULL ELSE count END,
          as_of = CASE WHEN tombstoned = 1 THEN 0 ELSE as_of END,
          tombstoned = 0
        """
      guard run(db, upsert, [id, generation, .text(origin)]) else { return nil }
      return write(db, key, count: count, asOf: asOf)
    } ?? .failed
  }

  func activeRows() -> [BadgeRow]? {
    transaction { db in
      query(db, "SELECT \(Self.columns) FROM badge_bindings WHERE tombstoned = 0", [], row: Self.decode)
    }
  }

  func row(_ key: BadgeKey) -> BadgeRow? {
    transaction { db in fetch(db, key) } ?? nil
  }
}

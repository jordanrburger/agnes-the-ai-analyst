import Foundation

enum ServerDisplay {
  static func host(_ origin: String) -> String {
    guard let url = URL(string: origin), let host = url.host else { return origin }
    return url.port.map { "\(host):\($0)" } ?? host
  }
}

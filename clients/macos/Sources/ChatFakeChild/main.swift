import Foundation

// A deliberately dumb child process used only by ChatSessionRunnerTests.
// Each mode exercises one property of the runner's byte pumps or shutdown
// escalation. It writes raw bytes to fd 1 / fd 2 and never buffers.

private func write(_ data: Data, to handle: FileHandle) {
  try? handle.write(contentsOf: data)
}

private let out = FileHandle.standardOutput
private let err = FileHandle.standardError
private let mode = CommandLine.arguments.dropFirst().first ?? ""

switch mode {
case "split-unicode":
  // One record whose multi-byte character straddles two writes, then a second
  // record, then a clean exit.
  let line = Data(#"{"type":"CLI_EXIT","op_id":null,"reason":"exit","exit_code":0,"session_id":"č"}"#.utf8)
  let cut = line.firstIndex(of: 0xC4)! + 1
  write(line.subdata(in: 0..<cut), to: out)
  Thread.sleep(forTimeInterval: 0.05)
  write(line.subdata(in: cut..<line.count), to: out)
  write(Data("\n".utf8), to: out)

case "big-line":
  // A single record far larger than any pipe buffer.
  let bytes = Int(CommandLine.arguments.dropFirst(2).first ?? "") ?? (4 * 1_024 * 1_024)
  let payload = String(repeating: "x", count: bytes)
  write(Data(#"{"type":"NOTICE","op_id":null,"payload":"#.utf8), to: out)
  write(Data("\"\(payload)\"}\n".utf8), to: out)
  // `hang` keeps the process alive afterwards, so a test can prove the runner
  // shut it down rather than the child leaving on its own.
  if CommandLine.arguments.dropFirst(3).first == "hang" {
    while true { Thread.sleep(forTimeInterval: 0.25) }
  }

case "endless-line":
  // Bytes forever and never a newline: an unterminated line with no end.
  let chunk = Data(String(repeating: "x", count: 4_096).utf8)
  write(Data(#"{"type":"NOTICE","op_id":null,"payload":""#.utf8), to: out)
  while true { write(chunk, to: out) }

case "flood-records":
  // Small, valid, numbered records as fast as the pipe takes them, forever.
  var seq = 0
  let pad = String(repeating: "p", count: 200)
  while true {
    write(Data("{\"type\":\"NOTICE\",\"op_id\":null,\"seq\":\(seq),\"pad\":\"\(pad)\"}\n".utf8), to: out)
    seq += 1
  }

case "partial-eof":
  // A complete record, then an unterminated fragment, then exit. The runner
  // must deliver the first and discard the second.
  write(Data("{\"type\":\"HELLO\",\"op_id\":null,\"protocol\":1,\"cli_version\":\"x\",\"capabilities\":[\"send\",\"cancel\",\"exit\"],\"limits\":{}}\n".utf8), to: out)
  write(Data("{\"type\":\"EVEN".utf8), to: out)
  exit(7)

case "ignore-sigterm":
  // Survives `exit`, EOF and SIGTERM; only SIGKILL stops it.
  signal(SIGTERM, SIG_IGN)
  signal(SIGINT, SIG_IGN)
  write(Data("{\"type\":\"HELLO\",\"op_id\":null,\"protocol\":1,\"cli_version\":\"x\",\"capabilities\":[\"send\",\"cancel\",\"exit\"],\"limits\":{}}\n".utf8), to: out)
  while true { Thread.sleep(forTimeInterval: 0.25) }

case "descendant-holds-pipe":
  // This process exits normally, but a descendant it spawns inherits fd 1/2
  // and keeps them open — the runner's read end must never see EOF from
  // this alone. Exercises the spec's "a descendant holding the pipe" case
  // (final review, finding 2): `.processExited` must still arrive, bounded
  // by the runner's own post-exit drain timer, not by this descendant ever
  // closing anything. `fork()` is unavailable when Foundation is linked (the
  // runtime is not fork-safe past that point) — spawning `/bin/sleep`
  // through `Process`, with `standardOutput`/`standardError` left unset so
  // it inherits this process's own (the runner's pipes), is the supported
  // equivalent.
  write(Data("{\"type\":\"HELLO\",\"op_id\":null,\"protocol\":1,\"cli_version\":\"x\",\"capabilities\":[\"send\",\"cancel\",\"exit\"],\"limits\":{}}\n".utf8), to: out)
  write(Data("{\"type\":\"CLI_EXIT\",\"op_id\":null,\"reason\":\"exit\",\"exit_code\":0,\"session_id\":\"s1\"}\n".utf8), to: out)
  let holder = Process()
  holder.executableURL = URL(fileURLWithPath: "/bin/sleep")
  // A safety net so a test failure never leaks a permanently-sleeping
  // process — it self-terminates well past any bound the test asserts on.
  holder.arguments = ["10"]
  try? holder.run()
  // This process exits normally right here; `holder` survives it, reparented
  // to launchd, still holding the pipe's write end open.

case "flood-stderr":
  // Far more than the 64 KiB ring; the runner must keep draining.
  let chunk = Data(String(repeating: "E", count: 4_096).utf8)
  for _ in 0..<256 { write(chunk, to: err) }
  write(Data("{\"type\":\"CLI_EXIT\",\"op_id\":null,\"reason\":\"exit\",\"exit_code\":0,\"session_id\":\"s1\"}\n".utf8), to: out)

default:
  FileHandle.standardError.write(Data("unknown mode: \(mode)\n".utf8))
  exit(64)
}

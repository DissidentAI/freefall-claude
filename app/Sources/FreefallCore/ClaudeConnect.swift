import Foundation

/// "Use my Claude plan": Claude Desktop or Claude Code drives Freefall over
/// MCP, on the user's own Claude plan, with no API key. The brain's
/// `freefall connect-claude` command does the work (src/freefall/connect_claude.py);
/// this file builds its arguments and reads its JSON, and is tested.
///
/// Anthropic lets only its own apps use a Claude Free, Pro, Max or Ultra plan,
/// and does not let other apps offer Claude.ai sign-in
/// (code.claude.com/docs/en/legal-and-compliance). So Freefall never signs in
/// to Claude and never plans with Claude on a plan: the user signs in inside
/// Claude Desktop or Claude Code, and Claude calls Freefall's tools
/// (`freefall mcp --no-api`). Freefall then looks at the screen and runs
/// Claude's lines through its safety gate, in the mode picked in the app.
public enum ClaudeConnect {
    /// The name in the provider list (BrainLaunch.providers) and in UserDefaults.
    /// With it selected, Freefall's own planner is `claude-plan:` in the brain
    /// (src/freefall/providers/claude_plan.py): it calls no model and sends
    /// nothing, Claude plans in its own app, and the session is not held in dry
    /// run as with the Demo model. Instant commands still run from push to talk.
    public static let providerName = "Claude plan"

    /// Where Claude Desktop is usually installed on a Mac.
    public static func desktopAppPaths(home: String) -> [String] {
        ["/Applications/Claude.app", home + "/Applications/Claude.app"]
    }

    /// Claude Desktop is installed (it can only be used signed in, so this counts as a Claude sign-in).
    public static func desktopInstalled(home: String = NSHomeDirectory(),
                                        exists: (String) -> Bool = { FileManager.default.fileExists(atPath: $0) }) -> Bool {
        desktopAppPaths(home: home).contains(where: exists)
    }

    public enum Target: String, CaseIterable, Sendable {
        case code, desktop

        /// The command's flag for this target.
        public var flag: String { "--" + rawValue }
        public var name: String { self == .code ? "Claude Code" : "Claude Desktop" }
        /// The key in the command's JSON.
        public var key: String { self == .code ? "claude_code" : "claude_desktop" }
    }

    /// One word from the command, per target.
    public enum Outcome: String, Sendable, Equatable {
        case added, replaced, present, different, missing, unsupported, failed
        case invalidConfig = "invalid-config"
        case noCLI = "no-cli"
        case unknown

        /// Freefall's tools are (now) in that Claude app.
        public var connected: Bool { self == .added || self == .replaced || self == .present }

        public func message(_ target: Target) -> String {
            switch self {
            case .added, .replaced:
                return target == .desktop
                    ? "Connected. Quit and reopen Claude Desktop to load Freefall."
                    : "Connected. Start a new Claude Code session to use Freefall."
            case .present: return "Connected."
            case .different: return "Another Freefall entry is set up in \(target.name). Replace it to use this Freefall."
            case .missing: return "Not connected yet."
            case .unsupported: return "Claude Desktop is not available on this system."
            case .failed: return "Could not change \(target.name)'s settings."
            case .invalidConfig:
                return "Claude Desktop's config file is not valid JSON. Fix it (Claude Desktop: Settings > Developer > Edit Config), then try again."
            case .noCLI: return "Claude Code is not installed. Install it from code.claude.com, then run claude auth login in Terminal."
            case .unknown: return "Freefall could not tell."
            }
        }
    }

    public struct Status: Equatable, Sendable {
        public var code: Outcome
        /// `claude auth status` said signed in (accounts.py's category).
        public var codeSignedIn: Bool
        public var desktop: Outcome
        /// Claude Desktop is installed.
        public var desktopApp: Bool

        public init(code: Outcome, codeSignedIn: Bool, desktop: Outcome, desktopApp: Bool = false) {
            self.code = code
            self.codeSignedIn = codeSignedIn
            self.desktop = desktop
            self.desktopApp = desktopApp
        }

        public func outcome(_ target: Target) -> Outcome { target == .code ? code : desktop }
    }

    /// One line for Settings and onboarding.
    public static let explainer =
        "Claude Desktop or Claude Code plans on your Claude plan and drives Freefall through its safety gate: "
        + "no API key, nothing billed per request. Claude's app sends the screenshots Claude asks for to Anthropic. "
        + "You sign in inside Claude's own app: Anthropic lets only its own apps use a Claude plan."

    /// `freefall connect-claude --json`: a report, changes nothing.
    public static let statusArguments = ["connect-claude", "--json"]

    /// Sets up `targets`; `replace` replaces another freefall entry.
    public static func arguments(_ targets: [Target], replace: Bool = false) -> [String] {
        ["connect-claude"] + targets.map(\.flag) + (replace ? ["--replace"] : []) + ["--json"]
    }

    /// The report, from the command's output (its last JSON line); nil when unreadable.
    public static func status(output: String) -> Status? {
        guard let obj = lastObject(output),
              let code = obj[Target.code.key] as? [String: Any],
              let desktop = obj[Target.desktop.key] as? [String: Any] else { return nil }
        return Status(code: outcome(code["freefall"]), codeSignedIn: (code["signed_in"] as? String) == "signed-in",
                      desktop: outcome(desktop["freefall"]), desktopApp: (desktop["app"] as? String) == "found")
    }

    /// The outcome per target set up, or the command's error sentence.
    public static func results(output: String) -> Result<[Target: Outcome], ConnectError> {
        guard let obj = lastObject(output) else { return .failure(ConnectError(message: "Freefall's brain did not answer.")) }
        if let error = obj["error"] as? String { return .failure(ConnectError(message: error)) }
        var out: [Target: Outcome] = [:]
        for t in Target.allCases where obj[t.key] != nil { out[t] = outcome(obj[t.key]) }
        return out.isEmpty ? .failure(ConnectError(message: "Freefall's brain did not answer.")) : .success(out)
    }

    public struct ConnectError: Error, Equatable {
        public var message: String
    }

    static func outcome(_ value: Any?) -> Outcome {
        (value as? String).flatMap(Outcome.init(rawValue:)) ?? .unknown
    }

    static func lastObject(_ output: String) -> [String: Any]? {
        for line in output.split(whereSeparator: \.isNewline).reversed() {
            let text = line.trimmingCharacters(in: .whitespaces)
            guard text.hasPrefix("{"), let data = text.data(using: .utf8),
                  let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else { continue }
            return obj
        }
        return nil
    }
}

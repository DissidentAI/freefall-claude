import Foundation
import Testing
@testable import FreefallCore

/// "Use my Claude plan": the brain's `freefall connect-claude` command, its
/// arguments and its JSON (src/freefall/connect_claude.py, tests/test_connect_claude.py).
@Suite struct ClaudeConnectTests {
    @Test func argumentsNeverChangeAnythingWithoutATarget() {
        #expect(ClaudeConnect.statusArguments == ["connect-claude", "--json"])
        #expect(ClaudeConnect.arguments([.code]) == ["connect-claude", "--code", "--json"])
        #expect(ClaudeConnect.arguments([.desktop], replace: true) == ["connect-claude", "--desktop", "--replace", "--json"])
    }

    @Test func readsTheReport() {
        let out = """
        some warning
        {"claude_code": {"cli": "found", "signed_in": "signed-in", "freefall": "present"}, "claude_desktop": {"config": "/x", "freefall": "missing"}, "server": {}}
        """
        let s = ClaudeConnect.status(output: out)
        #expect(s == ClaudeConnect.Status(code: .present, codeSignedIn: true, desktop: .missing))
        #expect(s?.outcome(.code).connected == true && s?.outcome(.desktop).connected == false)
    }

    @Test func unknownWordsAndBadOutput() {
        let s = ClaudeConnect.status(output: #"{"claude_code": {"cli": "missing", "signed_in": "missing", "freefall": "no-cli"}, "claude_desktop": {"freefall": "later"}}"#)
        #expect(s == ClaudeConnect.Status(code: .noCLI, codeSignedIn: false, desktop: .unknown))
        #expect(ClaudeConnect.status(output: "Traceback (most recent call last)") == nil)
        #expect(ClaudeConnect.status(output: "") == nil)
    }

    @Test func readsTheResults() {
        #expect(ClaudeConnect.results(output: #"{"claude_code": "added", "claude_desktop": "invalid-config"}"#)
            == .success([.code: .added, .desktop: .invalidConfig]))
        #expect(ClaudeConnect.results(output: #"{"error": "cannot import Freefall"}"#)
            == .failure(ClaudeConnect.ConnectError(message: "cannot import Freefall")))
        #expect(ClaudeConnect.results(output: "nothing") == .failure(ClaudeConnect.ConnectError(message: "Freefall's brain did not answer.")))
    }

    @Test func messagesSayWhatToDoNext() {
        #expect(ClaudeConnect.Outcome.added.message(.desktop).contains("reopen Claude Desktop"))
        #expect(ClaudeConnect.Outcome.noCLI.message(.code).contains("claude auth login"))
        #expect(ClaudeConnect.Outcome.different.message(.code).contains("Replace"))
        for o in [ClaudeConnect.Outcome.added, .replaced, .present] { #expect(o.connected) }
        for o in [ClaudeConnect.Outcome.missing, .different, .failed, .invalidConfig, .noCLI, .unsupported, .unknown] {
            #expect(!o.connected)
        }
    }

    @Test func explainerSaysNoAPIKeyAndWhereScreenshotsGo() {
        #expect(ClaudeConnect.explainer.contains("no API key"))
        #expect(ClaudeConnect.explainer.contains("Anthropic"))
    }
}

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

    @Test func readsWhetherClaudeDesktopIsInstalled() {
        let s = ClaudeConnect.status(output: #"{"claude_code": {"freefall": "no-cli"}, "claude_desktop": {"app": "found", "freefall": "missing"}}"#)
        #expect(s?.desktopApp == true)
        #expect(ClaudeConnect.desktopInstalled(home: "/home-of-someone", exists: { $0 == "/Applications/Claude.app" }))
        #expect(ClaudeConnect.desktopInstalled(home: "/home-of-someone", exists: { $0 == "/home-of-someone/Applications/Claude.app" }))
        #expect(!ClaudeConnect.desktopInstalled(home: "/home-of-someone", exists: { _ in false }))
    }

    @Test func theClaudePlanIsAProviderThatNeedsNoKeyAndIsNotDryRunOnly() {
        let p = BrainLaunch.provider(named: ClaudeConnect.providerName)
        #expect(p.name == ClaudeConnect.providerName && p.vendor == "claude-plan" && p.keyAccount == nil)
        #expect(!p.scripted)
        #expect(BrainLaunch.effectiveMode(requested: .background, provider: p.name, driveConsent: false) == .background)
        #expect(!ModelChoice.needsRealModel(provider: p.name, keySaved: { _ in false }))
        #expect(BrainLaunch.spec(provider: p.name, model: p.defaultModel) == "claude-plan:default")
        // Claude's app sends the screenshots Claude asks for to Anthropic.
        #expect(Disclosure.company(vendor: "claude-plan") == "Anthropic")
    }

    @Test func offeredAndPickedAfterTheChatGPTPlan() {
        let noKey: (String) -> Bool = { _ in false }
        #expect(ModelChoice.offer(provider: "Demo", chatgpt: .missing, keySaved: noKey, claude: true)?.provider
            == ClaudeConnect.providerName)
        #expect(ModelChoice.offer(provider: "Demo", chatgpt: .chatgpt, keySaved: noKey, claude: true)?.provider
            == ChatGPTPlan.providerName)
        #expect(ModelChoice.offer(provider: "Demo", chatgpt: .missing, keySaved: noKey)?.provider == nil)
        #expect(ModelChoice.firstWorking(keySaved: noKey, chatgpt: .missing, ollamaModels: [], claude: true).provider
            == ClaudeConnect.providerName)
        #expect(ModelChoice.firstWorking(keySaved: noKey, chatgpt: .chatgpt, ollamaModels: [], claude: true).provider
            == ChatGPTPlan.providerName)
        #expect(ModelChoice.firstWorking(keySaved: noKey, chatgpt: .missing, ollamaModels: []).provider == "Demo")
    }

    @Test func turningItOffNeverLandsOnDemoOrItself() {
        #expect(ModelChoice.providerAfterClaudeOff(previous: "OpenAI") == "OpenAI")
        #expect(ModelChoice.providerAfterClaudeOff(previous: "Demo") == ModelChoice.defaultProvider)
        #expect(ModelChoice.providerAfterClaudeOff(previous: ClaudeConnect.providerName) == ModelChoice.defaultProvider)
        #expect(ModelChoice.providerAfterClaudeOff(previous: nil) == ModelChoice.defaultProvider)
    }

    @Test func anthropicGetsAClaudeModelMenu() {
        let ids = ModelChoice.suggestedModels(provider: "Anthropic").map(\.id)
        #expect(ids.first == BrainLaunch.provider(named: "Anthropic").defaultModel)
        #expect(ids.allSatisfy { $0.hasPrefix("claude-") })
        #expect(ModelChoice.suggestedModels(provider: "OpenAI").isEmpty)
        #expect(ModelChoice.suggestedModels(provider: ClaudeConnect.providerName).isEmpty)
    }
}

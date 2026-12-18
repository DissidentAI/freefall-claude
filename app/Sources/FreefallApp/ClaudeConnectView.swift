import Foundation
import FreefallClient
import FreefallCore
import SwiftUI

/// Runs the brain's `freefall connect-claude` (ClaudeConnect, FreefallCore)
/// for Settings and onboarding: a report on open, and a setup only when the
/// user presses a button. Claude's sign-in is never touched: the command only
/// adds Freefall's MCP server to Claude Code or Claude Desktop.
final class ClaudeConnection: ObservableObject {
    @Published private(set) var status: ClaudeConnect.Status?
    @Published private(set) var working: ClaudeConnect.Target?
    @Published private(set) var notes: [ClaudeConnect.Target: String] = [:]
    @Published private(set) var unavailable = false
    /// The brain's command line for `connect-claude ...`; a fake tool in tests.
    var tool: ([String]) throws -> (executable: String, arguments: [String]) = {
        let c = try BrainProcess.tool($0)
        return (c.executable, c.arguments)
    }

    func refresh() {
        run(ClaudeConnect.statusArguments) { [weak self] output in
            guard let self else { return }
            if let s = ClaudeConnect.status(output: output) {
                self.status = s
                self.unavailable = false
            } else {
                self.unavailable = true
            }
        }
    }

    func connect(_ target: ClaudeConnect.Target, replace: Bool = false) {
        guard working == nil else { return }
        working = target
        notes[target] = nil
        run(ClaudeConnect.arguments([target], replace: replace)) { [weak self] output in
            guard let self else { return }
            self.working = nil
            switch ClaudeConnect.results(output: output) {
            case .success(let outcomes):
                self.notes[target] = outcomes[target]?.message(target)
            case .failure(let error):
                self.notes[target] = error.message
            }
            self.refresh()
        }
    }

    /// Runs the brain's command off the main thread; `done` gets its output on the main thread.
    private func run(_ arguments: [String], done: @escaping (String) -> Void) {
        guard let cmd = try? tool(arguments) else {
            unavailable = true
            working = nil
            return
        }
        DispatchQueue.global(qos: .userInitiated).async {
            let p = Process(), out = Pipe()
            p.executableURL = URL(fileURLWithPath: cmd.executable)
            p.arguments = cmd.arguments
            p.standardOutput = out
            p.standardError = FileHandle.nullDevice
            p.standardInput = FileHandle.nullDevice
            var text = ""
            if (try? p.run()) != nil {
                let data = out.fileHandleForReading.readDataToEndOfFile()
                p.waitUntilExit()
                text = String(decoding: data, as: UTF8.self)
            }
            DispatchQueue.main.async { done(text) }
        }
    }
}

/// "Use my Claude plan", as "Use my ChatGPT plan": on while the provider is
/// the Claude plan, which the user picks. The previous provider comes back
/// when it is turned off (never the Demo model).
extension AppState {
    var useClaudePlan: Bool { provider == ClaudeConnect.providerName }

    /// Claude Desktop, or a signed-in Claude Code, is on this Mac.
    var claudeAvailable: Bool { agentAccounts[.claude] == .signedIn || ClaudeConnect.desktopInstalled() }

    func setUseClaudePlan(_ on: Bool) {
        guard on != useClaudePlan else { return }
        providerPickedForMe = false
        if on {
            defaults.set(provider, forKey: "providerBeforeClaude")
            defaults.set(model, forKey: "modelBeforeClaude")
            provider = ClaudeConnect.providerName
            model = BrainLaunch.provider(named: provider).defaultModel
        } else {
            let before = defaults.string(forKey: "providerBeforeClaude")
            provider = ModelChoice.providerAfterClaudeOff(previous: before)
            model = (provider == before ? defaults.string(forKey: "modelBeforeClaude") : nil)
                ?? ModelChoice.preselectedModel(provider: provider)
        }
        brainSettingsChanged()
    }
}

/// "Use my Claude plan" in Settings > Models and in onboarding.
struct ClaudePlanRow: View {
    @ObservedObject var state: AppState
    /// Settings shows the on/off switch; onboarding selects with its card instead.
    var toggle = true
    @StateObject private var connection = ClaudeConnection()

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            if toggle {
                Toggle(isOn: Binding(get: { state.useClaudePlan }, set: { state.setUseClaudePlan($0) })) {
                    Text("Use my Claude plan")
                }
                .accessibilityHint(ClaudeConnect.explainer)
            } else {
                Text("Use my Claude plan").font(.body)
            }
            Text(ClaudeConnect.explainer).font(T.callout).foregroundStyle(P.ink2)
                .fixedSize(horizontal: false, vertical: true)
            if state.useClaudePlan {
                Text("Freefall's own push to talk now runs short commands only (scroll down, press return). Ask Claude for everything else.")
                    .font(T.caption).foregroundStyle(P.ink3).fixedSize(horizontal: false, vertical: true)
            }
            if connection.unavailable {
                Text("Freefall could not run its brain to check. Open Settings > Brain to see why.")
                    .font(T.caption).foregroundStyle(P.ink3)
            }
            ForEach(ClaudeConnect.Target.allCases, id: \.self) { target in
                row(target)
            }
            Text("Then ask Claude, for example: \"Use Freefall to open Safari.\" Freefall's mode, confirmations and Esc twice work as always.")
                .font(T.caption).foregroundStyle(P.ink3).fixedSize(horizontal: false, vertical: true)
        }
        .onAppear { connection.refresh() }
    }

    @ViewBuilder func row(_ target: ClaudeConnect.Target) -> some View {
        let outcome = connection.status?.outcome(target)
        VStack(alignment: .leading, spacing: 2) {
            HStack(spacing: 6) {
                Image(systemName: outcome?.connected == true ? "checkmark.circle.fill" : "circle")
                    .foregroundStyle(outcome?.connected == true ? P.landed : P.ink3).font(.system(size: 11))
                    .accessibilityHidden(true)
                Text(target.name).font(T.callout)
                if target == .code, let s = connection.status, s.code != .noCLI, !s.codeSignedIn {
                    Text("not signed in: run claude auth login in Terminal").font(T.caption).foregroundStyle(P.ink3)
                }
                Spacer(minLength: 8)
                if connection.working == target {
                    ProgressView().controlSize(.small)
                } else if let outcome, outcome != .unsupported, outcome != .noCLI, outcome != .present {
                    Button(outcome == .different ? "Replace" : "Connect") {
                        connection.connect(target, replace: outcome == .different)
                    }
                    .disabled(connection.working != nil)
                    .accessibilityHint("Adds Freefall's MCP server to \(target.name). Claude's sign-in is not touched.")
                }
            }
            if let note = note(target, outcome) {
                Text(note).font(T.caption).foregroundStyle(P.ink3).fixedSize(horizontal: false, vertical: true)
            }
        }
    }

    /// The last setup's result, else what the report says (nothing for "not connected yet").
    func note(_ target: ClaudeConnect.Target, _ outcome: ClaudeConnect.Outcome?) -> String? {
        if let n = connection.notes[target] { return n }
        if target == .desktop, let s = connection.status, !s.desktopApp, outcome != .unsupported, outcome?.connected != true {
            return "Claude Desktop is not installed on this Mac. Get it at claude.ai/download and sign in, then Connect."
        }
        guard let outcome, outcome != .missing else { return nil }
        return outcome.message(target)
    }
}

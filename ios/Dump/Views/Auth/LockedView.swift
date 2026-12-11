import SwiftUI

/// A sign-in is saved on this phone: Face ID (or the passcode) unlocks it.
struct LockedView: View {
    @Environment(AppModel.self) private var model
    @State private var isUnlocking = false

    var body: some View {
        VStack(spacing: 24) {
            Spacer()
            Text("Dump").font(.largeTitle.bold())
            Text("Your trip photos, sorted for you.").foregroundStyle(.secondary)
            Spacer()
            if let message = model.errorMessage {
                Text(message).foregroundStyle(.red).multilineTextAlignment(.center)
            }
            Button {
                Task { await unlock() }
            } label: {
                Label("Unlock with Face ID", systemImage: "faceid")
                    .frame(maxWidth: .infinity)
            }
            .buttonStyle(.borderedProminent)
            .controlSize(.large)
            .disabled(isUnlocking)
            Button("Sign in with Apple instead") { model.useAppleInstead() }
                .disabled(isUnlocking)
        }
        .padding(32)
        // Ask for Face ID straight away, as a returning person expects.
        .task { await unlock() }
    }

    private func unlock() async {
        guard !isUnlocking else { return }
        isUnlocking = true
        await model.unlock()
        isUnlocking = false
    }
}

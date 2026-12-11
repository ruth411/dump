import SwiftUI

/// "Pick your Dump ID": shown after the first sign-in, before anything else
/// (TASK-63). It can't be changed later, so the rules are shown as you type.
struct DumpIDSetupView: View {
    @Environment(AppModel.self) private var model
    @State private var text = ""
    @State private var serverError: String?
    @State private var isSaving = false

    private var candidate: String { DumpID.normalize(text) }
    private var problem: String? { text.isEmpty ? nil : DumpID.problem(with: candidate) }

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    HStack(spacing: 2) {
                        Text("@").foregroundStyle(.secondary)
                        TextField("sam_lee", text: $text)
                            .textInputAutocapitalization(.never)
                            .autocorrectionDisabled()
                            .onChange(of: text) { serverError = nil }
                            .onSubmit { Task { await save() } }
                    }
                } header: {
                    Text("Friends add you by your Dump ID")
                } footer: {
                    if let message = serverError ?? problem {
                        Text(message).foregroundStyle(.red)
                    } else {
                        Text("3–20 characters: lowercase letters, numbers, _ and ., starting with a letter. You can't change it later.")
                    }
                }
                Button {
                    Task { await save() }
                } label: {
                    if isSaving { ProgressView() } else { Text("Continue") }
                }
                .disabled(text.isEmpty || problem != nil || isSaving)
            }
            .navigationTitle("Pick your Dump ID")
            .toolbar {
                Button("Sign out") { Task { await model.signOut() } }
            }
        }
    }

    private func save() async {
        guard problem == nil, !text.isEmpty, !isSaving else { return }
        isSaving = true
        defer { isSaving = false }
        do {
            try await model.chooseDumpID(text)
        } catch let error as APIError {
            serverError = error.message
        } catch {
            serverError = APIError.transport("").message
        }
    }
}

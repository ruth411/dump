import SwiftUI
import VisionKit

/// Find someone by exact Dump ID (typed, scanned or from a link), then ask.
struct AddFriendView: View {
    @Environment(AppModel.self) private var app
    @Environment(\.dismiss) private var dismiss
    let initialDumpID: String?
    @State private var model: AddFriendModel?
    @State private var isScanning = false

    var body: some View {
        NavigationStack {
            Group {
                if let model { form(model) } else { ProgressView() }
            }
            .navigationTitle("Add friend")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("Done") { dismiss() }
                }
            }
        }
        .task {
            let model = AddFriendModel(
                session: app.session, myDumpID: app.me?.dumpId, initialDumpID: initialDumpID
            )
            self.model = model
            if initialDumpID != nil { await model.search() }
        }
        .sheet(isPresented: $isScanning) {
            QRScannerView { text in
                isScanning = false
                Task { await model?.useScanned(text) }
            }
            .ignoresSafeArea()
        }
    }

    @ViewBuilder
    private func form(_ model: AddFriendModel) -> some View {
        @Bindable var model = model
        Form {
            Section {
                HStack(spacing: 2) {
                    Text("@").foregroundStyle(.secondary)
                    TextField("their_dump_id", text: $model.query)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                        .onSubmit { Task { await model.search() } }
                }
                Button("Find") { Task { await model.search() } }
                    .disabled(model.query.isEmpty || model.state == .searching)
                if DataScannerViewController.isSupported {
                    Button {
                        isScanning = true
                    } label: {
                        Label("Scan their QR code", systemImage: "qrcode.viewfinder")
                    }
                }
            } footer: {
                Text("Type their exact Dump ID. There's no search, so people can only be found if they share their ID.")
            }
            result(model)
        }
    }

    @ViewBuilder
    private func result(_ model: AddFriendModel) -> some View {
        switch model.state {
        case .idle:
            EmptyView()
        case .searching:
            Section { ProgressView() }
        case let .found(person), let .sending(person):
            Section {
                PersonRow(user: person)
                Button("Send friend request") { Task { await model.send() } }
                    .disabled(model.state == .sending(person))
            }
        case let .requested(person):
            Section {
                PersonRow(user: person)
                Text("Request sent. They'll show up in Friends once they accept.")
                    .foregroundStyle(.secondary)
            }
        case let .friends(person):
            Section {
                PersonRow(user: person)
                Text("You're friends now.").foregroundStyle(.secondary)
            }
        case let .failed(message):
            Section { Text(message).foregroundStyle(.red) }
        }
    }
}

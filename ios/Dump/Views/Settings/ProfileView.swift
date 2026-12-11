import SwiftUI

/// Your @Dump ID, as a QR code and a link to share (TASK-63), and sign out.
struct ProfileView: View {
    @Environment(AppModel.self) private var model

    var body: some View {
        NavigationStack {
            List {
                if let me = model.me, let dumpID = me.dumpId {
                    Section {
                        VStack(spacing: 12) {
                            Text(me.displayName).font(.title2.bold())
                            Text("@\(dumpID)").font(.title3).foregroundStyle(.secondary)
                            if let image = QRCode.image(for: DumpID.link(for: dumpID).absoluteString) {
                                Image(uiImage: image)
                                    .interpolation(.none)
                                    .resizable()
                                    .scaledToFit()
                                    .frame(width: 220, height: 220)
                                    .accessibilityLabel("QR code for @\(dumpID)")
                            }
                            Text("Friends can scan this to add you.")
                                .font(.footnote)
                                .foregroundStyle(.secondary)
                            ShareLink(
                                item: DumpID.link(for: dumpID),
                                message: Text("Add me on Dump: @\(dumpID)")
                            ) {
                                Label("Share my Dump ID", systemImage: "square.and.arrow.up")
                            }
                            .buttonStyle(.borderedProminent)
                        }
                        .frame(maxWidth: .infinity)
                        .padding(.vertical)
                    }
                }
                Section {
                    Button("Sign out", role: .destructive) {
                        Task { await model.signOut() }
                    }
                }
            }
            .navigationTitle("Profile")
        }
    }
}

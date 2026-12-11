import SwiftUI

/// Friends, requests waiting for you, and requests you sent (TASK-63).
struct FriendsView: View {
    @Environment(AppModel.self) private var app
    @State private var model: FriendsModel?
    @State private var adding: AddFriendTarget?
    @State private var leaving: Friend?

    /// The add-friend sheet, optionally for a Dump ID from a link.
    struct AddFriendTarget: Identifiable {
        let dumpID: String?
        var id: String { dumpID ?? "" }
    }

    var body: some View {
        NavigationStack {
            Group {
                if let model { list(model) } else { ProgressView() }
            }
            .navigationTitle("Friends")
            .toolbar {
                Button {
                    adding = AddFriendTarget(dumpID: nil)
                } label: {
                    Label("Add friend", systemImage: "person.badge.plus")
                }
            }
            .sheet(item: $adding, onDismiss: { Task { await model?.load() } }) { target in
                AddFriendView(initialDumpID: target.dumpID)
            }
        }
        .task {
            let model = FriendsModel(session: app.session)
            self.model = model
            await model.load()
        }
        .onChange(of: app.pendingFriendLink, initial: true) { _, link in
            guard let link else { return }
            adding = AddFriendTarget(dumpID: link)
            app.pendingFriendLink = nil
        }
    }

    @ViewBuilder
    private func list(_ model: FriendsModel) -> some View {
        List {
            if let message = model.errorMessage {
                Text(message).foregroundStyle(.red)
            }
            if !model.incoming.isEmpty {
                Section("Wants to be friends") {
                    ForEach(model.incoming) { request in
                        HStack {
                            PersonRow(user: request.fromUser)
                            Spacer()
                            Button("Accept") { Task { await model.accept(request) } }
                                .buttonStyle(.borderedProminent)
                            Button("Decline") { Task { await model.decline(request) } }
                                .buttonStyle(.bordered)
                        }
                    }
                }
            }
            if !model.outgoing.isEmpty {
                Section("Waiting for them") {
                    ForEach(model.outgoing) { request in
                        HStack {
                            PersonRow(user: request.toUser)
                            Spacer()
                            Button("Cancel") { Task { await model.cancel(request) } }
                                .buttonStyle(.bordered)
                        }
                    }
                }
            }
            Section("Friends") {
                if model.friends.isEmpty, !model.isLoading {
                    Text("Add friends by their Dump ID, or share yours from Profile.")
                        .foregroundStyle(.secondary)
                }
                ForEach(model.friends) { friend in
                    PersonRow(user: friend.user)
                        .swipeActions {
                            Button("Remove", role: .destructive) { leaving = friend }
                        }
                }
            }
        }
        .buttonStyle(.borderless)
        .refreshable { await model.load() }
        .confirmationDialog(
            "Remove @\(leaving?.user.dumpId ?? "")?",
            isPresented: Binding(get: { leaving != nil }, set: { if !$0 { leaving = nil } }),
            titleVisibility: .visible
        ) {
            Button("Remove friend", role: .destructive) {
                if let friend = leaving { Task { await model.unfriend(friend) } }
            }
        } message: {
            Text("Albums you share stay shared.")
        }
    }
}

/// A person's name and @Dump ID.
struct PersonRow: View {
    let user: PublicUser

    var body: some View {
        VStack(alignment: .leading) {
            Text(user.displayName)
            Text("@\(user.dumpId)").font(.subheadline).foregroundStyle(.secondary)
        }
    }
}

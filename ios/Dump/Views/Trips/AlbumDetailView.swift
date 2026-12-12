import SwiftUI

/// One album: add photos, see uploads and members (TASK-37). The owner adds
/// and removes people and can delete the album; members can leave (TASK-56).
struct AlbumDetailView: View {
    let albumID: UUID
    /// Called once I've left or deleted it, so the list drops it.
    let onGone: () -> Void
    @Environment(AppModel.self) private var app
    @Environment(UploadCenter.self) private var uploads
    @Environment(\.dismiss) private var dismiss
    @State private var model: AlbumModel?
    @State private var picking = false
    @State private var addingPeople = false
    @State private var confirmLeave = false
    @State private var confirmDelete = false
    @State private var removing: AlbumMember?

    var body: some View {
        Group {
            if let model { content(model) } else { ProgressView() }
        }
        .navigationTitle(model?.album?.name ?? "")
        .task {
            guard model == nil, let me = app.me else { return }
            let model = AlbumModel(albumID: albumID, me: me.id, session: app.session)
            self.model = model
            await model.load()
        }
    }

    @ViewBuilder
    private func content(_ model: AlbumModel) -> some View {
        List {
            if let message = model.errorMessage {
                Text(message).foregroundStyle(.red)
            }
            if let album = model.album {
                Section {
                    Text(AlbumDates.text(album)).foregroundStyle(.secondary)
                    if let description = album.description {
                        Text(description)
                    }
                }
                photos(album)
                members(model)
                Section {
                    if model.isOwner {
                        Button("Delete album", role: .destructive) { confirmDelete = true }
                    } else {
                        Button("Leave album", role: .destructive) { confirmLeave = true }
                    }
                }
            }
        }
        .refreshable { await model.load() }
        .sheet(isPresented: $picking) { picker(model) }
        .sheet(isPresented: $addingPeople) { AddMembersView(model: model) }
        .confirmationDialog(
            "Delete this album?", isPresented: $confirmDelete, titleVisibility: .visible
        ) {
            Button("Delete album", role: .destructive) { Task { await close { await model.delete() } } }
        } message: {
            Text("Everyone's photos in it are deleted too. This can't be undone.")
        }
        .confirmationDialog(
            "Leave this album?", isPresented: $confirmLeave, titleVisibility: .visible
        ) {
            Button("Leave album", role: .destructive) { Task { await close { await model.leave() } } }
        } message: {
            Text("Your photos stay in the album. Only the owner can add you back.")
        }
        .confirmationDialog(
            "Remove \(removing?.displayName ?? "")?",
            isPresented: Binding(get: { removing != nil }, set: { if !$0 { removing = nil } }),
            titleVisibility: .visible, presenting: removing
        ) { member in
            Button("Remove", role: .destructive) { Task { await model.remove(member) } }
        } message: { _ in
            Text("Their photos stay in the album.")
        }
    }

    @ViewBuilder
    private func photos(_ album: Album) -> some View {
        Section("Photos") {
            Button {
                picking = true
            } label: {
                Label("Add photos", systemImage: "photo.badge.plus")
            }
            if let queue = uploads.existingQueue(for: album.id), !queue.items.isEmpty {
                NavigationLink {
                    UploadQueueView(queue: queue)
                } label: {
                    VStack(alignment: .leading, spacing: 6) {
                        Text("Uploads: \(queue.uploadedCount) of \(queue.items.count)")
                        ProgressView(value: queue.progress)
                    }
                }
            }
        }
    }

    @ViewBuilder
    private func members(_ model: AlbumModel) -> some View {
        Section("People") {
            ForEach(model.members) { member in
                HStack {
                    VStack(alignment: .leading) {
                        Text(member.userId == app.me?.id ? "You" : member.displayName)
                        if let id = member.dumpId {
                            Text("@\(id)").font(.subheadline).foregroundStyle(.secondary)
                        }
                    }
                    Spacer()
                    if member.role == .owner {
                        Text("Owner").font(.caption).foregroundStyle(.secondary)
                    }
                }
                .swipeActions {
                    if model.isOwner, member.role != .owner {
                        Button("Remove", role: .destructive) { removing = member }
                    }
                }
            }
            if model.isOwner {
                Button {
                    addingPeople = true
                } label: {
                    Label("Add people", systemImage: "person.badge.plus")
                }
            }
        }
    }

    @ViewBuilder
    private func picker(_ model: AlbumModel) -> some View {
        if let album = model.album,
           let pickerModel = PhotoPickerModel(
               library: PhotoKitLibrary(), tripStart: album.dateStart, tripEnd: album.dateEnd
           ) {
            PhotoPickerView(model: pickerModel) { chosen in
                uploads.queue(for: album.id).add(chosen)
            }
        }
    }

    private func close(_ action: () async -> Bool) async {
        if await action() {
            onGone()
            dismiss()
        }
    }
}

/// The owner picks friends who aren't in the album yet.
struct AddMembersView: View {
    let model: AlbumModel
    @Environment(\.dismiss) private var dismiss
    @State private var loaded = false

    var body: some View {
        NavigationStack {
            List {
                if let message = model.errorMessage {
                    Text(message).foregroundStyle(.red)
                }
                ForEach(model.addableFriends) { friend in
                    HStack {
                        PersonRow(user: friend)
                        Spacer()
                        Button("Add") { Task { await model.add(friend) } }
                            .buttonStyle(.borderedProminent)
                    }
                }
            }
            .overlay {
                if loaded, model.addableFriends.isEmpty {
                    ContentUnavailableView(
                        "No one to add", systemImage: "person.2",
                        description: Text("All your friends are here. Add friends in the Friends tab first.")
                    )
                }
            }
            .navigationTitle("Add people")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .confirmationAction) {
                    Button("Done") { dismiss() }
                }
            }
            .task {
                await model.loadFriends()
                loaded = true
            }
        }
    }
}

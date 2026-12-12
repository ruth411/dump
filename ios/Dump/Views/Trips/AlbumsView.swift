import SwiftUI

/// Albums I'm in, newest first, and "New album" (TASK-37).
struct AlbumsView: View {
    @Environment(AppModel.self) private var app
    @State private var model: AlbumsModel?
    @State private var creating = false
    @State private var path = NavigationPath()

    var body: some View {
        NavigationStack(path: $path) {
            Group {
                if let model { list(model) } else { ProgressView() }
            }
            .navigationTitle("Albums")
            .toolbar {
                Button {
                    creating = true
                } label: {
                    Label("New album", systemImage: "plus")
                }
            }
            .sheet(isPresented: $creating) {
                if let model {
                    NewAlbumView(model: model) { album in path.append(album) }
                }
            }
            .navigationDestination(for: Album.self) { album in
                AlbumDetailView(albumID: album.id) { model?.forget(album.id) }
            }
        }
        .task {
            let model = AlbumsModel(session: app.session)
            self.model = model
            await model.load()
        }
    }

    @ViewBuilder
    private func list(_ model: AlbumsModel) -> some View {
        List {
            if let message = model.errorMessage {
                Text(message).foregroundStyle(.red)
            }
            ForEach(model.albums) { album in
                NavigationLink(value: album) {
                    VStack(alignment: .leading) {
                        Text(album.name)
                        Text(AlbumDates.text(album)).font(.subheadline).foregroundStyle(.secondary)
                    }
                }
            }
        }
        .overlay {
            if model.albums.isEmpty, !model.isLoading, model.errorMessage == nil {
                ContentUnavailableView {
                    Label("No albums yet", systemImage: "photo.stack")
                } description: {
                    Text("Make one for your trip, then add your friends.")
                } actions: {
                    Button("New album") { creating = true }.buttonStyle(.borderedProminent)
                }
            }
        }
        .refreshable { await model.load() }
    }
}

/// "1 Jun – 3 Jun 2026", from an album's YYYY-MM-DD days.
enum AlbumDates {
    static func text(_ album: Album) -> String {
        guard let start = TripDates.day(album.dateStart, .current),
              let end = TripDates.day(album.dateEnd, .current)
        else { return "\(album.dateStart) – \(album.dateEnd)" }
        if start == end { return start.formatted(date: .abbreviated, time: .omitted) }
        return (start..<end.addingTimeInterval(1)).formatted(
            .interval.day().month(.abbreviated).year()
        )
    }
}

/// Name, days and an optional description; I become the owner.
struct NewAlbumView: View {
    let model: AlbumsModel
    let onCreated: (Album) -> Void
    @Environment(\.dismiss) private var dismiss
    @State private var name = ""
    @State private var description = ""
    @State private var start = Date()
    @State private var end = Date()
    @State private var saving = false

    var body: some View {
        NavigationStack {
            Form {
                TextField("Name", text: $name)
                DatePicker("Starts", selection: $start, displayedComponents: .date)
                DatePicker("Ends", selection: $end, in: start..., displayedComponents: .date)
                TextField("Description (optional)", text: $description, axis: .vertical)
                    .lineLimit(2...5)
                if let message = model.errorMessage {
                    Text(message).foregroundStyle(.red)
                }
            }
            .navigationTitle("New album")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("Cancel") { dismiss() }
                }
                ToolbarItem(placement: .confirmationAction) {
                    Button("Create") { Task { await create() } }
                        .disabled(saving || name.trimmingCharacters(in: .whitespaces).isEmpty)
                }
            }
            .onAppear { model.errorMessage = nil }
        }
    }

    private func create() async {
        saving = true
        defer { saving = false }
        if let album = await model.create(name: name, description: description, start: start, end: end) {
            dismiss()
            onCreated(album)
        }
    }
}

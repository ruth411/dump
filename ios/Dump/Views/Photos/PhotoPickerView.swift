import SwiftUI

/// Pick photos from the trip's days to add to an album (TASK-9).
/// Shown from the album screen (TASK-37), which hands the choice to the upload queue.
struct PhotoPickerView: View {
    @State var model: PhotoPickerModel
    /// Called with the chosen photos, oldest first.
    let onUpload: ([LibraryAsset]) -> Void
    @Environment(\.dismiss) private var dismiss
    @Environment(\.openURL) private var openURL
    @State private var start = Date()
    @State private var end = Date()

    private let columns = [GridItem(.adaptive(minimum: 96), spacing: 2)]

    var body: some View {
        NavigationStack {
            content
                .navigationTitle("Add photos")
                .navigationBarTitleDisplayMode(.inline)
                .toolbar { toolbar }
                .safeAreaInset(edge: .bottom) { uploadButton }
        }
        .task {
            start = model.startDate
            end = model.endDate
            await model.load()
        }
    }

    @ViewBuilder private var content: some View {
        if model.access == .denied {
            ContentUnavailableView {
                Label("No access to photos", systemImage: "photo.badge.exclamationmark")
            } description: {
                Text("Let Dump see your photos in Settings to add them to this album.")
            } actions: {
                Button("Open Settings") { openSettings() }
            }
        } else {
            ScrollView {
                VStack(alignment: .leading, spacing: 12) {
                    dates
                    if model.access == .limited {
                        Label(
                            "You've shared only some photos with Dump. Share more in Settings.",
                            systemImage: "info.circle"
                        )
                        .font(.footnote)
                        .foregroundStyle(.secondary)
                        .onTapGesture { openSettings() }
                    }
                    if let error = model.errorMessage {
                        Text(error).font(.footnote).foregroundStyle(.red)
                    }
                    grid
                }
                .padding(.horizontal)
            }
            .overlay {
                if model.isLoading && model.assets.isEmpty {
                    ProgressView()
                } else if model.assets.isEmpty && model.access != nil {
                    ContentUnavailableView(
                        "No photos on these days", systemImage: "calendar",
                        description: Text("Try other dates.")
                    )
                }
            }
        }
    }

    private var dates: some View {
        HStack {
            DatePicker("From", selection: $start, displayedComponents: .date)
            DatePicker("To", selection: $end, displayedComponents: .date)
        }
        .labelsHidden()
        .onChange(of: start) { Task { await model.setDates(start: start, end: end) } }
        .onChange(of: end) { Task { await model.setDates(start: start, end: end) } }
    }

    private var grid: some View {
        LazyVGrid(columns: columns, spacing: 2) {
            ForEach(model.assets) { asset in
                let chosen = model.selection.contains(asset.id)
                AssetThumbnail(id: asset.id)
                    .aspectRatio(1, contentMode: .fill)
                    .overlay(alignment: .bottomTrailing) {
                        Image(systemName: chosen ? "checkmark.circle.fill" : "circle")
                            .font(.title3)
                            .foregroundStyle(chosen ? Color.accentColor : .white)
                            .shadow(radius: 2)
                            .padding(4)
                    }
                    .opacity(chosen ? 1 : 0.85)
                    .onTapGesture { model.toggle(asset.id) }
                    .accessibilityAddTraits(chosen ? [.isButton, .isSelected] : .isButton)
            }
        }
    }

    @ToolbarContentBuilder private var toolbar: some ToolbarContent {
        ToolbarItem(placement: .cancellationAction) {
            Button("Cancel") { dismiss() }
        }
        ToolbarItem(placement: .primaryAction) {
            if !model.assets.isEmpty && model.selection.count == model.assets.count {
                Button("Deselect all") { model.clearSelection() }
            } else {
                Button("Select all") { model.selectAll() }.disabled(model.assets.isEmpty)
            }
        }
    }

    private var uploadButton: some View {
        Button {
            onUpload(model.selectedAssets)
            dismiss()
        } label: {
            Text(model.selection.isEmpty ? "Choose photos" : "Upload \(model.selection.count) photos")
                .frame(maxWidth: .infinity)
        }
        .buttonStyle(.borderedProminent)
        .controlSize(.large)
        .disabled(model.selection.isEmpty)
        .padding()
        .background(.bar)
    }

    private func openSettings() {
        if let url = URL(string: UIApplication.openSettingsURLString) { openURL(url) }
    }
}

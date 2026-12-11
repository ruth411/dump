import SwiftUI

/// Albums arrive with TASK-37; until then this tab says what's coming.
struct AlbumsView: View {
    var body: some View {
        NavigationStack {
            ContentUnavailableView(
                "No albums yet",
                systemImage: "photo.stack",
                description: Text("Albums you create or are added to will show up here.")
            )
            .navigationTitle("Albums")
        }
    }
}

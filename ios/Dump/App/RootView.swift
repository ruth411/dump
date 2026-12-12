import SwiftUI

/// Shows the screen for where the person is in signing in.
struct RootView: View {
    @Environment(AppModel.self) private var model
    @Environment(UploadCenter.self) private var uploads

    var body: some View {
        Group {
            switch model.phase {
            case .starting:
                ProgressView()
            case .locked:
                LockedView()
            case .signedOut:
                SignInView()
            case .needsDumpID:
                DumpIDSetupView()
            case .ready:
                MainTabView()
            }
        }
        .task { await model.start() }
        // Another person may sign in next; they don't inherit these uploads.
        .onChange(of: model.phase) { _, phase in
            if phase == .signedOut { uploads.removeAll() }
        }
    }
}

/// The signed-in app.
struct MainTabView: View {
    @Environment(AppModel.self) private var model
    @State private var tab = Tab.albums

    enum Tab { case albums, friends, profile }

    var body: some View {
        TabView(selection: $tab) {
            AlbumsView()
                .tabItem { Label("Albums", systemImage: "photo.stack") }
                .tag(Tab.albums)
            FriendsView()
                .tabItem { Label("Friends", systemImage: "person.2") }
                .tag(Tab.friends)
            ProfileView()
                .tabItem { Label("Profile", systemImage: "person.crop.circle") }
                .tag(Tab.profile)
        }
        // A shared Dump link opens the Friends tab, which shows that person.
        .onChange(of: model.pendingFriendLink, initial: true) { _, link in
            if link != nil { tab = .friends }
        }
    }
}

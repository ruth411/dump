import SwiftUI

/// The Dump app: sign in, then albums, friends and your profile.
@main
struct DumpApp: App {
    @State private var model = AppModel(
        client: APIClient(baseURL: AppConfig.apiBaseURL),
        store: KeychainTokenStore()
    )

    var body: some Scene {
        WindowGroup {
            RootView()
                .environment(model)
                .onOpenURL { model.open($0) }
        }
    }
}

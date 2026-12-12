import SwiftUI

/// The Dump app: sign in, then albums, friends and your profile.
@main
struct DumpApp: App {
    @State private var model: AppModel
    /// Each album's uploads, kept while moving around the app (TASK-37).
    @State private var uploads: UploadCenter

    init() {
        let model = AppModel(
            client: APIClient(baseURL: AppConfig.apiBaseURL),
            store: KeychainTokenStore()
        )
        let uploads = UploadCenter(session: model.session, source: PhotoKitSource())
        model.onSigningOut = { uploads.removeAll() }
        _model = State(initialValue: model)
        _uploads = State(initialValue: uploads)
    }

    var body: some Scene {
        WindowGroup {
            RootView()
                .environment(model)
                .environment(uploads)
                .onOpenURL { model.open($0) }
        }
    }
}

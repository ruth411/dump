import Foundation
import Testing
@testable import Dump

@MainActor
@Suite("Signing in")
struct AppModelTests {
    private func refreshServer(dumpID: String?, status: Int = 200) -> FakeServer {
        FakeServer { request in
            switch request.url?.path() {
            case "/api/v1/auth/refresh":
                if status != 200 { return (status, ["detail": "Invalid refresh token"]) }
                return (200, tokensJSON(access: "a2", refresh: "r2", dumpID: dumpID))
            case "/api/v1/auth/logout":
                return (204, nil)
            case "/api/v1/me/dump-id":
                let wanted = body(of: request)["dump_id"] as? String
                if wanted == "taken" { return (409, ["detail": "Dump ID is taken"]) }
                return (200, meJSON(dumpID: wanted))
            default:
                return (404, ["detail": "Not Found"])
            }
        }
    }

    @Test func savedSignInShowsFaceIDScreen() async {
        let model = AppModel(client: client(refreshServer(dumpID: "sam")), store: FakeTokenStore(token: "r1"))
        await model.start()
        #expect(model.phase == .locked)
    }

    @Test func noSavedSignInShowsSignInWithApple() async {
        let model = AppModel(client: client(refreshServer(dumpID: "sam")), store: FakeTokenStore())
        await model.start()
        #expect(model.phase == .signedOut)
    }

    @Test func unlockWithDumpIDOpensTheApp() async {
        let store = FakeTokenStore(token: "r1")
        let model = AppModel(client: client(refreshServer(dumpID: "sam")), store: store)
        await model.start()
        await model.unlock()
        guard case let .ready(me) = model.phase else {
            Issue.record("phase \(model.phase)")
            return
        }
        #expect(me.dumpId == "sam")
        #expect(store.saved == "r2")
    }

    @Test func unlockWithoutDumpIDAsksForOne() async throws {
        let model = AppModel(client: client(refreshServer(dumpID: nil)), store: FakeTokenStore(token: "r1"))
        await model.start()
        await model.unlock()
        guard case .needsDumpID = model.phase else {
            Issue.record("phase \(model.phase)")
            return
        }
        await #expect(throws: APIError.conflict("Dump ID is taken")) {
            try await model.chooseDumpID("taken")
        }
        try await model.chooseDumpID(" @Sam_Lee ")
        #expect(model.me?.dumpId == "sam_lee")
        guard case .ready = model.phase else {
            Issue.record("phase \(model.phase)")
            return
        }
    }

    @Test func rejectedSavedSignInShowsSignInWithApple() async {
        let store = FakeTokenStore(token: "r1")
        let model = AppModel(client: client(refreshServer(dumpID: "sam", status: 401)), store: store)
        await model.start()
        await model.unlock()
        #expect(model.phase == .signedOut)
        #expect(store.saved == nil)
    }

    @Test func cancelledFaceIDStaysOnTheFaceIDScreen() async {
        let store = FakeTokenStore(token: "r1")
        store.readError = TokenStoreError.cancelled
        let model = AppModel(client: client(refreshServer(dumpID: "sam")), store: store)
        await model.start()
        await model.unlock()
        #expect(model.phase == .locked)
        #expect(store.saved == "r1")
    }

    @Test func offlineUnlockKeepsTheSavedSignIn() async {
        let store = FakeTokenStore(token: "r1")
        let model = AppModel(
            client: client(FakeServer { _ in throw URLError(.notConnectedToInternet) }), store: store
        )
        await model.start()
        await model.unlock()
        #expect(model.phase == .locked)
        #expect(model.errorMessage == "Can't reach Dump. Check your connection.")
        #expect(store.saved == "r1")
    }

    @Test func signOutForgetsEverything() async {
        let api = refreshServer(dumpID: "sam")
        let store = FakeTokenStore(token: "r1")
        let model = AppModel(client: client(api), store: store)
        await model.start()
        await model.unlock()
        await model.signOut()
        #expect(model.phase == .signedOut)
        #expect(store.saved == nil)
        #expect(api.count("POST", "/api/v1/auth/logout") == 1)
    }

    @Test func dumpLinksAreQueuedForTheFriendsTab() {
        let model = AppModel(client: client(refreshServer(dumpID: "sam")), store: FakeTokenStore())
        model.open(URL(string: "dump://user/Alex")!)
        #expect(model.pendingFriendLink == "alex")
        model.pendingFriendLink = nil
        model.open(URL(string: "https://example.com/user/alex")!)
        #expect(model.pendingFriendLink == nil)
    }
}

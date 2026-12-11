import Foundation
import Testing
@testable import Dump

@Suite("Session")
struct SessionTests {
    /// /me answers 401 to the expired token "old" and 200 to anything else.
    private func server(refreshDelay: Duration = .zero, refreshStatus: Int = 200) -> FakeServer {
        FakeServer { request in
            switch request.url?.path() {
            case "/api/v1/auth/refresh":
                try await Task.sleep(for: refreshDelay)
                if refreshStatus != 200 { return (refreshStatus, ["detail": "Invalid refresh token"]) }
                return (200, tokensJSON(access: "new", refresh: "r2"))
            case "/api/v1/me":
                return bearer(request) == "Bearer old" ? (401, ["detail": "Not signed in"]) : (200, meJSON())
            default:
                return (404, ["detail": "Not Found"])
            }
        }
    }

    @Test func expiredAccessTokenIsRefreshedOnceAndRetried() async throws {
        let api = server()
        let store = FakeTokenStore()
        let session = Session(client: client(api), store: store)
        await session.begin(with: try decodeTokens(access: "old", refresh: "r1"))
        let me = try await session.me()
        #expect(me.dumpId == "sam")
        #expect(api.count("POST", "/api/v1/auth/refresh") == 1)
        #expect(bearer(api.requests.last!) == "Bearer new")
        #expect(body(of: api.requests[1])["refresh_token"] as? String == "r1")
        // The rotated refresh token replaces the saved one.
        #expect(store.saved == "r2")
    }

    @Test func simultaneousExpiredCallsShareOneRefresh() async throws {
        // Two refreshes with the same token would look like reuse to the server.
        let api = server(refreshDelay: .milliseconds(100))
        let session = Session(client: client(api), store: FakeTokenStore())
        await session.begin(with: try decodeTokens(access: "old", refresh: "r1"))
        async let first = session.me()
        async let second = session.me()
        async let third = session.me()
        _ = try await (first, second, third)
        #expect(api.count("POST", "/api/v1/auth/refresh") == 1)
    }

    @Test func rejectedRefreshEndsTheSignIn() async throws {
        let api = server(refreshStatus: 401)
        let store = FakeTokenStore()
        let session = Session(client: client(api), store: store)
        let ended = Flag()
        await session.setOnSignedOut { await ended.set() }
        await session.begin(with: try decodeTokens(access: "old", refresh: "r1"))
        await #expect(throws: APIError.unauthorized) { _ = try await session.me() }
        #expect(store.saved == nil)
        #expect(await ended.value)
    }

    @Test func endLogsOutAndForgets() async throws {
        let api = FakeServer { _ in (204, nil) }
        let store = FakeTokenStore()
        let session = Session(client: client(api), store: store)
        await session.begin(with: try decodeTokens(access: "a", refresh: "r1"))
        #expect(store.saved == "r1")
        await session.end()
        #expect(api.count("POST", "/api/v1/auth/logout") == 1)
        #expect(body(of: api.requests[0])["refresh_token"] as? String == "r1")
        #expect(store.saved == nil)
    }
}

actor Flag {
    private(set) var value = false
    func set() { value = true }
}

func decodeTokens(access: String, refresh: String, dumpID: String? = "sam") throws -> TokenResponse {
    let data = try JSONSerialization.data(
        withJSONObject: tokensJSON(access: access, refresh: refresh, dumpID: dumpID)
    )
    return try APIClient.decoder.decode(TokenResponse.self, from: data)
}

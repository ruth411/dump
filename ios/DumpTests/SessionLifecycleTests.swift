import Foundation
import Testing
@testable import Dump

/// TASK-77: a refresh reply that arrives after sign-out or a new sign-in
/// belongs to the old session and must change nothing.
@Suite("Session lifecycle")
struct SessionLifecycleTests {
    /// /me refuses the expired token "old"; the refresh reply waits for `gate`.
    private func server(gate: Gate, refreshStatus: Int = 200) -> FakeServer {
        FakeServer { request in
            switch request.url?.path() {
            case "/api/v1/auth/refresh":
                await gate.wait()
                if refreshStatus != 200 { return (refreshStatus, ["detail": "Invalid refresh token"]) }
                return (200, tokensJSON(access: "old-new", refresh: "old-r2"))
            case "/api/v1/auth/logout":
                return (204, nil)
            case "/api/v1/me":
                return bearer(request) == "Bearer old" ? (401, ["detail": "Not signed in"]) : (200, meJSON())
            default:
                return (404, nil)
            }
        }
    }

    private func expiredCall(_ session: Session) -> Task<Me, Error> {
        Task { try await session.me() }
    }

    @Test func lateRefreshAfterSignOutDoesNotSignBackIn() async throws {
        let gate = Gate()
        let api = server(gate: gate)
        let store = FakeTokenStore()
        let session = Session(client: client(api), store: store)
        await session.begin(with: try decodeTokens(access: "old", refresh: "r1"))
        let call = expiredCall(session)
        await waitFor(api, "POST", "/api/v1/auth/refresh")
        await session.end()
        #expect(store.saved == nil)
        await gate.open()
        await #expect(throws: (any Error).self) { _ = try await call.value }
        #expect(store.saved == nil)
        #expect(api.count("GET", "/api/v1/me") == 1)
    }

    @Test func lateRefreshAfterNewSignInKeepsTheNewAccount() async throws {
        let gate = Gate()
        let api = server(gate: gate)
        let store = FakeTokenStore()
        let session = Session(client: client(api), store: store)
        await session.begin(with: try decodeTokens(access: "old", refresh: "r1"))
        let call = expiredCall(session)
        await waitFor(api, "POST", "/api/v1/auth/refresh")
        await session.begin(with: try decodeTokens(access: "acct2", refresh: "new-account-refresh"))
        await gate.open()
        await #expect(throws: (any Error).self) { _ = try await call.value }
        #expect(store.saved == "new-account-refresh")
        // The old call never retried, so nothing went out as the wrong account.
        #expect(api.count("GET", "/api/v1/me") == 1)
        _ = try await session.me()
        #expect(bearer(api.requests.last!) == "Bearer acct2")
    }

    @Test func lateRefusalDoesNotEndTheNewSignIn() async throws {
        let gate = Gate()
        let api = server(gate: gate, refreshStatus: 401)
        let store = FakeTokenStore()
        let session = Session(client: client(api), store: store)
        let ended = Flag()
        await session.setOnSignedOut { await ended.set() }
        await session.begin(with: try decodeTokens(access: "old", refresh: "r1"))
        let call = expiredCall(session)
        await waitFor(api, "POST", "/api/v1/auth/refresh")
        await session.begin(with: try decodeTokens(access: "acct2", refresh: "new-account-refresh"))
        await gate.open()
        await #expect(throws: (any Error).self) { _ = try await call.value }
        #expect(store.saved == "new-account-refresh")
        #expect(await ended.value == false)
        _ = try await session.me()
        #expect(bearer(api.requests.last!) == "Bearer acct2")
    }

    @Test func signOutClearsLocallyBeforeTheServerAnswers() async throws {
        let gate = Gate()
        let api = FakeServer { _ in
            await gate.wait()
            return (204, nil)
        }
        let store = FakeTokenStore()
        let session = Session(client: client(api), store: store)
        await session.begin(with: try decodeTokens(access: "a", refresh: "r1"))
        let ending = Task { await session.end() }
        await waitFor(api, "POST", "/api/v1/auth/logout")
        #expect(store.saved == nil)
        await gate.open()
        await ending.value
    }
}

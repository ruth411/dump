import Foundation

/// The signed-in person's tokens, and the calls made with them.
///
/// The access token lives only in memory. The refresh token is kept here and
/// in the `TokenStore`, and is replaced on every refresh (the server rotates
/// it). Calls that get 401 refresh once and retry. Simultaneous 401s share a
/// single refresh: refreshing twice with the same token would make the server
/// treat the second as reuse.
///
/// Every sign-in, account switch and sign-out starts a new generation. Work
/// begun in an older generation (a call, or a refresh whose reply arrives
/// late) can't save tokens, end the newer sign-in, or retry as the new
/// account; it fails with `CancellationError` instead (TASK-77).
actor Session {
    private let client: APIClient
    private let store: TokenStore
    private var accessToken: String?
    private var refreshToken: String?
    private var refreshing: Task<TokenResponse, Error>?
    private var onSignedOut: (@Sendable () async -> Void)?
    private var generation = 0 {
        didSet { generationNow.set(generation) }
    }
    private nonisolated let generationNow = LockedInt()

    init(client: APIClient, store: TokenStore) {
        self.client = client
        self.store = store
    }

    /// Called when the server ends the sign-in, so the app shows sign-in again.
    func setOnSignedOut(_ handler: @escaping @Sendable () async -> Void) {
        onSignedOut = handler
    }

    /// Starts a session from a fresh sign-in.
    func begin(with tokens: TokenResponse) {
        startOver()
        apply(tokens)
    }

    /// Resumes a saved sign-in: swaps the saved refresh token for new tokens.
    func resume(refreshToken saved: String) async throws -> Me {
        startOver()
        accessToken = nil
        refreshToken = saved
        return try await refreshOnce().user
    }

    /// Ends the sign-in here and on the server (best effort when offline).
    func end() async {
        // Forget first, so nothing that finishes meanwhile can restore it.
        let token = refreshToken
        forget()
        if let token {
            try? await client.logout(token)
        }
    }

    /// An authorized call; refreshes once and retries if the access token expired.
    func send<Reply: Decodable>(
        _ method: String, _ path: String, body: (any Encodable)? = nil,
        as _: Reply.Type = Reply.self
    ) async throws -> Reply {
        try await authorized { token in
            try await self.client.send(method, path, body: body, accessToken: token)
        }
    }

    /// An authorized call whose reply has no body.
    func sendNoReply(_ method: String, _ path: String, body: (any Encodable)? = nil) async throws {
        try await authorized { token in
            try await self.client.sendNoReply(method, path, body: body, accessToken: token)
        }
    }

    /// The current sign-in's number, readable without waiting (TASK-86).
    /// Work bound to it fails with `CancellationError` once it changes.
    nonisolated var currentGeneration: Int { generationNow.value }

    /// An authorized call of any other shape (uploads): same refresh and retry.
    /// With `expectedGeneration`, it is refused unless that sign-in is still
    /// the current one, checked as the request starts (TASK-86).
    func withAccessToken<Reply>(
        expectedGeneration: Int? = nil,
        _ call: @Sendable (APIClient, String?) async throws -> Reply
    ) async throws -> Reply {
        try await authorized(expectedGeneration: expectedGeneration) { token in
            try await call(self.client, token)
        }
    }

    private func authorized<Reply>(
        expectedGeneration: Int? = nil,
        _ call: @Sendable (String?) async throws -> Reply
    ) async throws -> Reply {
        let started = generation
        if let expectedGeneration, expectedGeneration != started {
            throw CancellationError()
        }
        let used = accessToken
        do {
            let reply = try await call(used)
            try ensureCurrent(started)
            return reply
        } catch APIError.unauthorized {
            try ensureCurrent(started)
            // Another call may already have refreshed while this one waited.
            if let current = accessToken, current != used {
                let reply = try await call(current)
                try ensureCurrent(started)
                return reply
            }
            let tokens = try await refreshOnce()
            try ensureCurrent(started)
            let reply = try await call(tokens.accessToken)
            try ensureCurrent(started)
            return reply
        }
    }

    private func refreshOnce() async throws -> TokenResponse {
        if let refreshing {
            return try await refreshing.value
        }
        guard let token = refreshToken else {
            throw APIError.unauthorized
        }
        // The task stores the result itself, so it is in place before any
        // of the callers waiting on it resume.
        let started = generation
        let task = Task { try await performRefresh(token, generation: started) }
        refreshing = task
        defer {
            // A newer generation may have its own refresh in flight by now.
            if generation == started { refreshing = nil }
        }
        return try await task.value
    }

    private func performRefresh(_ token: String, generation started: Int) async throws -> TokenResponse {
        do {
            let tokens = try await client.refresh(token)
            try ensureCurrent(started)
            apply(tokens)
            return tokens
        } catch APIError.unauthorized {
            // A refusal for an older sign-in says nothing about the current one.
            try ensureCurrent(started)
            // The server ended this sign-in: forget it everywhere.
            forget()
            await onSignedOut?()
            throw APIError.unauthorized
        }
    }

    private func apply(_ tokens: TokenResponse) {
        accessToken = tokens.accessToken
        refreshToken = tokens.refreshToken
        // Without a device passcode the Keychain refuses protected items; the
        // person then simply signs in with Apple on the next launch.
        try? store.save(tokens.refreshToken)
    }

    private func startOver() {
        generation += 1
        refreshing?.cancel()
        refreshing = nil
    }

    private func ensureCurrent(_ started: Int) throws {
        if started != generation { throw CancellationError() }
    }

    private func forget() {
        startOver()
        accessToken = nil
        refreshToken = nil
        store.clear()
    }
}

/// An Int readable from any thread.
final class LockedInt: @unchecked Sendable {
    private let lock = NSLock()
    private var stored = 0

    var value: Int { lock.withLock { stored } }

    func set(_ value: Int) { lock.withLock { stored = value } }
}

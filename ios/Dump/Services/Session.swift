import Foundation

/// The signed-in person's tokens, and the calls made with them.
///
/// The access token lives only in memory. The refresh token is kept here and
/// in the `TokenStore`, and is replaced on every refresh (the server rotates
/// it). Calls that get 401 refresh once and retry. Simultaneous 401s share a
/// single refresh: refreshing twice with the same token would make the server
/// treat the second as reuse.
actor Session {
    private let client: APIClient
    private let store: TokenStore
    private var accessToken: String?
    private var refreshToken: String?
    private var refreshing: Task<TokenResponse, Error>?
    private var onSignedOut: (@Sendable () async -> Void)?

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
        apply(tokens)
    }

    /// Resumes a saved sign-in: swaps the saved refresh token for new tokens.
    func resume(refreshToken saved: String) async throws -> Me {
        refreshToken = saved
        return try await refreshOnce().user
    }

    /// Ends the sign-in here and on the server (best effort when offline).
    func end() async {
        if let refreshToken {
            try? await client.logout(refreshToken)
        }
        forget()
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

    private func authorized<Reply>(
        _ call: @Sendable (String?) async throws -> Reply
    ) async throws -> Reply {
        let used = accessToken
        do {
            return try await call(used)
        } catch APIError.unauthorized {
            // Another call may already have refreshed while this one waited.
            if let current = accessToken, current != used {
                return try await call(current)
            }
            let tokens = try await refreshOnce()
            return try await call(tokens.accessToken)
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
        let task = Task { try await performRefresh(token) }
        refreshing = task
        defer { refreshing = nil }
        return try await task.value
    }

    private func performRefresh(_ token: String) async throws -> TokenResponse {
        do {
            let tokens = try await client.refresh(token)
            apply(tokens)
            return tokens
        } catch APIError.unauthorized {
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

    private func forget() {
        accessToken = nil
        refreshToken = nil
        store.clear()
    }
}

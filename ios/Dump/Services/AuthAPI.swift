import Foundation

/// Sign-in calls, made before there is an access token.
extension APIClient {
    private struct FullName: Encodable {
        let givenName: String?
        let familyName: String?
    }

    private struct AppleSignIn: Encodable {
        let identityToken: String
        let nonce: String
        let fullName: FullName?
    }

    private struct RefreshBody: Encodable {
        let refreshToken: String
    }

    /// Step one of sign-in: a single-use nonce to pass (hashed) to Apple.
    func newNonce() async throws -> NonceResponse {
        try await send("POST", "/api/v1/auth/nonce")
    }

    /// Exchanges Apple's identity token and the raw nonce for Dump tokens.
    /// Apple shares the name only on the very first sign-in.
    func signInWithApple(
        identityToken: String, nonce: String, name: PersonNameComponents?
    ) async throws -> TokenResponse {
        let fullName = name.map { FullName(givenName: $0.givenName, familyName: $0.familyName) }
        return try await send(
            "POST", "/api/v1/auth/apple",
            body: AppleSignIn(identityToken: identityToken, nonce: nonce, fullName: fullName)
        )
    }

    /// Swaps a refresh token for a new pair; the old one stops working.
    func refresh(_ refreshToken: String) async throws -> TokenResponse {
        try await send("POST", "/api/v1/auth/refresh", body: RefreshBody(refreshToken: refreshToken))
    }

    /// Ends this sign-in on the server.
    func logout(_ refreshToken: String) async throws {
        try await sendNoReply("POST", "/api/v1/auth/logout", body: RefreshBody(refreshToken: refreshToken))
    }
}

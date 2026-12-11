import Foundation
import Observation

/// Holds the server's nonce for the next Sign in with Apple attempt (TASK-71).
///
/// Apple's request is built synchronously when the button is tapped, so the
/// nonce is fetched beforehand. Each nonce works once and for 10 minutes, so a
/// new one is fetched after every attempt and before it gets old.
@MainActor
@Observable
final class SignInModel {
    private(set) var nonce: String?
    private(set) var errorMessage: String?
    private var fetchedAt: Date?
    private let client: APIClient
    private let now: () -> Date

    /// Refetch well before the server's 10-minute limit.
    static let maxAge: TimeInterval = 8 * 60

    init(client: APIClient, now: @escaping () -> Date = Date.init) {
        self.client = client
        self.now = now
    }

    /// Whether the button can start sign-in.
    var isReady: Bool {
        guard nonce != nil, let fetchedAt else { return false }
        return now().timeIntervalSince(fetchedAt) < Self.maxAge
    }

    /// Fetches a fresh nonce.
    func prepare() async {
        errorMessage = nil
        do {
            nonce = try await client.newNonce().nonce
            fetchedAt = now()
        } catch let error as APIError {
            nonce = nil
            errorMessage = error.message
        } catch {
            nonce = nil
            errorMessage = APIError.transport("").message
        }
    }

    /// Hands out the nonce for one attempt; it can't be used again.
    func takeNonce() -> String? {
        defer {
            nonce = nil
            fetchedAt = nil
        }
        return isReady ? nonce : nil
    }
}

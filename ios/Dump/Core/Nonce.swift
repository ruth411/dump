import CryptoKit
import Foundation

/// Sign in with Apple nonces. The server issues the raw nonce (TASK-71); Apple
/// is given its SHA-256, which comes back inside the identity token.
enum Nonce {
    /// Lowercase hex SHA-256, the same digest the server compares against.
    static func sha256Hex(_ raw: String) -> String {
        SHA256.hash(data: Data(raw.utf8)).map { String(format: "%02x", $0) }.joined()
    }
}

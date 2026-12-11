import Foundation
import LocalAuthentication
import Security

/// Why the saved sign-in could not be read.
enum TokenStoreError: Error, Equatable {
    /// Nothing is saved.
    case notFound
    /// The person cancelled Face ID (or the passcode prompt), or it failed.
    case cancelled
    /// Any other Keychain error.
    case failed(OSStatus)
}

/// Where the refresh token is kept between launches.
protocol TokenStore: Sendable {
    /// Whether a sign-in is saved, without asking for Face ID.
    func hasRefreshToken() -> Bool
    /// Asks for Face ID (passcode as fallback), then returns the saved token.
    func readRefreshToken(reason: String) async throws -> String
    /// Saves a token, replacing any earlier one. Never prompts.
    func save(_ token: String) throws
    /// Forgets the saved token.
    func clear()
}

/// The refresh token in the Keychain, released only after Face ID or the
/// device passcode (decision 2026-12-08). It never leaves this device.
struct KeychainTokenStore: TokenStore {
    var service = "\(Bundle.main.bundleIdentifier ?? "dump").session"
    var account = "refresh-token"

    private var baseQuery: [String: Any] {
        [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecAttrAccount as String: account,
        ]
    }

    func hasRefreshToken() -> Bool {
        let context = LAContext()
        context.interactionNotAllowed = true
        var query = baseQuery
        query[kSecUseAuthenticationContext as String] = context
        query[kSecReturnAttributes as String] = true
        let status = SecItemCopyMatching(query as CFDictionary, nil)
        // A protected item that would need Face ID reports "interaction not allowed".
        return status == errSecSuccess || status == errSecInteractionNotAllowed
    }

    func readRefreshToken(reason: String) async throws -> String {
        let context = LAContext()
        context.localizedReason = reason
        var query = baseQuery
        query[kSecUseAuthenticationContext as String] = context
        query[kSecReturnData as String] = true
        let request = query
        // SecItemCopyMatching waits for Face ID, so keep it off the main thread.
        return try await withCheckedThrowingContinuation { continuation in
            DispatchQueue.global(qos: .userInitiated).async {
                var item: CFTypeRef?
                let status = SecItemCopyMatching(request as CFDictionary, &item)
                switch status {
                case errSecSuccess:
                    if let data = item as? Data, let token = String(data: data, encoding: .utf8) {
                        continuation.resume(returning: token)
                    } else {
                        continuation.resume(throwing: TokenStoreError.failed(status))
                    }
                case errSecItemNotFound:
                    continuation.resume(throwing: TokenStoreError.notFound)
                case errSecUserCanceled, errSecAuthFailed:
                    continuation.resume(throwing: TokenStoreError.cancelled)
                default:
                    continuation.resume(throwing: TokenStoreError.failed(status))
                }
            }
        }
    }

    func save(_ token: String) throws {
        clear()
        var error: Unmanaged<CFError>?
        guard let access = SecAccessControlCreateWithFlags(
            nil, kSecAttrAccessibleWhenPasscodeSetThisDeviceOnly, .userPresence, &error
        ) else {
            throw TokenStoreError.failed(errSecParam)
        }
        var item = baseQuery
        item[kSecValueData as String] = Data(token.utf8)
        item[kSecAttrAccessControl as String] = access
        let status = SecItemAdd(item as CFDictionary, nil)
        guard status == errSecSuccess else { throw TokenStoreError.failed(status) }
    }

    func clear() {
        SecItemDelete(baseQuery as CFDictionary)
    }
}

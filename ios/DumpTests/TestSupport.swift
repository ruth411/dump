import Foundation
@testable import Dump

/// A pretend backend: records requests and answers from a closure.
final class FakeServer: HTTPTransport, @unchecked Sendable {
    typealias Handler = @Sendable (URLRequest) async throws -> (Int, Any?)

    private let lock = NSLock()
    private var recorded: [URLRequest] = []
    private let handler: Handler

    init(_ handler: @escaping Handler) {
        self.handler = handler
    }

    var requests: [URLRequest] { lock.withLock { recorded } }

    func count(_ method: String, _ path: String) -> Int {
        requests.filter { $0.httpMethod == method && $0.url?.path() == path }.count
    }

    func send(_ request: URLRequest) async throws -> (Data, HTTPURLResponse) {
        lock.withLock { recorded.append(request) }
        let (status, json) = try await handler(request)
        let data = try json.map { try JSONSerialization.data(withJSONObject: $0) } ?? Data()
        let response = HTTPURLResponse(
            url: request.url!, statusCode: status, httpVersion: nil, headerFields: nil
        )!
        return (data, response)
    }
}

/// A Keychain stand-in.
final class FakeTokenStore: TokenStore, @unchecked Sendable {
    private let lock = NSLock()
    private var token: String?
    /// What reading the token does instead of returning it (e.g. cancelled Face ID).
    var readError: Error?

    init(token: String? = nil) {
        self.token = token
    }

    var saved: String? { lock.withLock { token } }

    func hasRefreshToken() -> Bool { saved != nil }

    func readRefreshToken(reason _: String) async throws -> String {
        if let readError { throw readError }
        guard let token = saved else { throw TokenStoreError.notFound }
        return token
    }

    func save(_ token: String) throws { lock.withLock { self.token = token } }

    func clear() { lock.withLock { token = nil } }
}

func body(of request: URLRequest) -> [String: Any] {
    guard let data = request.httpBody,
          let object = try? JSONSerialization.jsonObject(with: data) as? [String: Any]
    else { return [:] }
    return object
}

let samID = UUID()
let alexID = UUID()

func meJSON(dumpID: String? = "sam") -> [String: Any] {
    [
        "id": samID.uuidString,
        "email": "sam@privaterelay.appleid.com",
        "display_name": "Sam Lee",
        "avatar_url": NSNull(),
        "dump_id": dumpID ?? NSNull(),
    ]
}

func tokensJSON(access: String, refresh: String, dumpID: String? = "sam") -> [String: Any] {
    [
        "access_token": access,
        "refresh_token": refresh,
        "token_type": "bearer",
        "expires_in": 900,
        "user": meJSON(dumpID: dumpID),
    ]
}

func userJSON(_ id: UUID, _ dumpID: String) -> [String: Any] {
    ["id": id.uuidString, "dump_id": dumpID, "display_name": dumpID.capitalized, "avatar_url": NSNull()]
}

func requestJSON(id: UUID = UUID(), from: [String: Any], to: [String: Any], accepted: Bool = false) -> [String: Any] {
    [
        "id": id.uuidString,
        "status": accepted ? "accepted" : "pending",
        "from_user": from,
        "to_user": to,
        "created_at": "2026-12-10T12:00:00.123456+00:00",
        "accepted_at": accepted ? "2026-12-10T12:05:00.5+00:00" : NSNull(),
    ]
}

func client(_ server: FakeServer) -> APIClient {
    APIClient(baseURL: URL(string: "https://api.test")!, transport: server)
}

func bearer(_ request: URLRequest) -> String? {
    request.value(forHTTPHeaderField: "Authorization")
}

/// Holds a fake reply back until the test lets it go.
actor Gate {
    private var isOpen = false
    private var waiters: [CheckedContinuation<Void, Never>] = []

    func wait() async {
        if isOpen { return }
        await withCheckedContinuation { waiters.append($0) }
    }

    func open() {
        isOpen = true
        waiters.forEach { $0.resume() }
        waiters = []
    }
}

/// Waits until the fake server has seen a request.
func waitFor(_ server: FakeServer, _ method: String, _ path: String) async {
    while server.count(method, path) == 0 {
        try? await Task.sleep(for: .milliseconds(5))
    }
}

import Foundation
import Testing
@testable import Dump

/// Hands over library files only when the test lets it, counting reads begun.
final class HeldSource: PhotoSourcing, @unchecked Sendable {
    let gate = Gate()
    private let lock = NSLock()
    private var started = 0

    var readsStarted: Int { lock.withLock { started } }

    func file(for asset: LibraryAsset) async throws -> PhotoFile {
        lock.withLock { started += 1 }
        await gate.wait()
        return PhotoFile(filename: asset.id, contentType: "image/jpeg", data: Data(asset.id.utf8))
    }
}

actor Tally {
    private(set) var count = 0
    func add() { count += 1 }
}

private let album = UUID()
private let uploadPath = "/api/v1/trips/\(album.uuidString)/photos"

private func accepted(_ request: URLRequest) -> (Int, Any?) {
    (200, ["results": [[
        "filename": "x", "outcome": "accepted",
        "photo": ["id": UUID().uuidString, "status": "processing"], "error": NSNull(),
    ]]])
}

private func uploads(_ server: FakeServer, by token: String) -> Int {
    server.requests.filter { $0.url?.path() == uploadPath && bearer($0) == "Bearer \(token)" }.count
}

private func assets(_ count: Int) -> [LibraryAsset] {
    (1...count).map { LibraryAsset(id: "photo-\($0)", createdAt: nil) }
}

/// Signs the first person out and the next one in, as the app would.
private func switchAccount(_ session: Session) async throws {
    await session.end()
    await session.begin(with: try decodeTokens(access: "b", refresh: "rb"))
}

private func until(_ condition: @escaping () -> Bool) async {
    while !condition() { try? await Task.sleep(for: .milliseconds(5)) }
}

@MainActor
@Suite("Uploads and signing out (TASK-86)")
struct UploadSignOutTests {
    private func signedIn(_ server: FakeServer) async throws -> Session {
        let session = Session(client: client(server), store: FakeTokenStore())
        await session.begin(with: try decodeTokens(access: "a", refresh: "ra"))
        return session
    }

    private func server(_ upload: @escaping FakeServer.Handler = { accepted($0) }) -> FakeServer {
        FakeServer { request in
            switch request.url?.path() {
            case "/api/v1/auth/logout": return (204, nil)
            case uploadPath: return try await upload(request)
            default: return (404, nil)
            }
        }
    }

    @Test func photosReadDuringASwitchAreNeverSentAsTheNextPerson() async throws {
        let server = server()
        let session = try await signedIn(server)
        let source = HeldSource()
        let queue = UploadCenter(session: session, source: source).queue(for: album)
        queue.add(assets(4))
        await until { source.readsStarted == 3 }

        try await switchAccount(session)  // the queue isn't even told
        await source.gate.open()
        await queue.waitUntilIdle()

        #expect(uploads(server, by: "b") == 0)
        #expect(queue.items.map(\.state) == Array(repeating: .failed("Upload stopped."), count: 4))
    }

    @Test func signingOutStopsEveryQueueAtOnce() async throws {
        let server = server()
        let session = try await signedIn(server)
        let source = HeldSource()
        let center = UploadCenter(session: session, source: source)
        let queue = center.queue(for: album)
        queue.add(assets(4))
        await until { source.readsStarted == 3 }

        center.removeAll()

        #expect(queue.items.map(\.state) == Array(repeating: .failed("Upload stopped."), count: 4))
        #expect(!queue.isRunning)
        try await switchAccount(session)
        await source.gate.open()
        try await Task.sleep(for: .milliseconds(50))
        #expect(server.count("POST", uploadPath) == 0)
        #expect(source.readsStarted == 3)  // the fourth never started
    }

    @Test func aStoppedQueueSendsNothingEvenBeforeTheSessionEnds() async throws {
        // Sign-out stops the queues first, then ends the session.
        let server = server()
        let session = try await signedIn(server)
        let source = HeldSource()
        let center = UploadCenter(session: session, source: source)
        let queue = center.queue(for: album)
        queue.add(assets(4))
        await until { source.readsStarted == 3 }

        center.removeAll()
        await source.gate.open()
        try await Task.sleep(for: .milliseconds(50))

        #expect(server.count("POST", uploadPath) == 0)
        #expect(source.readsStarted == 3)
    }

    @Test func aRetryWaitingAcrossASwitchIsNotSentAsTheNextPerson() async throws {
        let server = server { _ in (500, nil) }
        let session = try await signedIn(server)
        let waiting = Gate()
        let delays = Tally()
        let center = UploadCenter(session: session, source: FakeSource()) { _ in
            await delays.add()
            await waiting.wait()
        }
        let queue = center.queue(for: album)
        queue.add(assets(1))
        while await delays.count == 0 { try await Task.sleep(for: .milliseconds(5)) }

        try await switchAccount(session)
        await waiting.open()
        await queue.waitUntilIdle()

        #expect(uploads(server, by: "a") == 1)
        #expect(uploads(server, by: "b") == 0)
        #expect(queue.items.first?.state == .failed("Upload stopped."))
    }

    @Test func stoppingDuringAnUploadSendsNothingMore() async throws {
        let held = Gate()
        let server = server { request in
            await held.wait()
            return accepted(request)
        }
        let session = try await signedIn(server)
        let center = UploadCenter(session: session, source: FakeSource())
        let queue = center.queue(for: album)
        queue.add(assets(5))
        await until { server.count("POST", uploadPath) == 3 }

        center.removeAll()
        try await switchAccount(session)
        await held.open()
        try await Task.sleep(for: .milliseconds(50))

        #expect(server.count("POST", uploadPath) == 3)
        #expect(uploads(server, by: "b") == 0)
        #expect(queue.items.map(\.state) == Array(repeating: .failed("Upload stopped."), count: 5))
    }

    @Test func signOutStopsUploadsBeforeTheServerAnswers() async throws {
        let logout = Gate()
        let server = FakeServer { request in
            if request.url?.path() == "/api/v1/auth/logout" { await logout.wait() }
            return (204, nil)
        }
        let model = AppModel(client: client(server), store: FakeTokenStore())
        await model.session.begin(with: try decodeTokens(access: "a", refresh: "ra"))
        var stopped = false
        model.onSigningOut = { stopped = true }

        let signingOut = Task { await model.signOut() }
        await waitFor(server, "POST", "/api/v1/auth/logout")

        #expect(stopped)  // while the logout call is still out
        await logout.open()
        await signingOut.value
    }
}

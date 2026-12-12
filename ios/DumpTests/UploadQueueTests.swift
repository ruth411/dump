import Foundation
import Testing
@testable import Dump

private let tripID = UUID()
private let uploadPath = "/api/v1/trips/\(tripID.uuidString)/photos"

private func resultJSON(
    _ filename: String, _ outcome: String = "accepted", error: String? = nil
) -> [String: Any] {
    [
        "results": [[
            "filename": filename,
            "outcome": outcome,
            "photo": outcome == "rejected"
                ? NSNull() : ["id": UUID().uuidString, "status": "processing"] as Any,
            "error": error.map { $0 as Any } ?? NSNull(),
        ]],
    ]
}

private func file(_ name: String = "IMG_0001.HEIC") -> PhotoFile {
    PhotoFile(filename: name, contentType: "image/heic", data: Data("bytes-\(name)".utf8))
}

// MARK: - The request

@Suite("Photo upload request")
struct PhotoUploadRequestTests {
    @Test func multipartBodyHasOneFilePart() {
        var form = MultipartForm(boundary: "B")
        form.addFile(field: "files", filename: "IMG_1.HEIC", contentType: "image/heic", data: Data("xyz".utf8))

        let expected = "--B\r\n"
            + "Content-Disposition: form-data; name=\"files\"; filename=\"IMG_1.HEIC\"\r\n"
            + "Content-Type: image/heic\r\n\r\n"
            + "xyz\r\n"
            + "--B--\r\n"
        #expect(String(decoding: form.finished(), as: UTF8.self) == expected)
        #expect(form.contentType == "multipart/form-data; boundary=B")
    }

    @Test func filenamesCantBreakTheHeader() {
        var form = MultipartForm(boundary: "B")
        form.addFile(field: "files", filename: "a\"b\r\nc.jpg", contentType: "image/jpeg", data: Data())

        let text = String(decoding: form.finished(), as: UTF8.self)
        #expect(text.contains("filename=\"a%22bc.jpg\""))
    }

    @Test func uploadPostsTheFileWithTheTokenAndDecodesTheResult() async throws {
        let server = FakeServer { _ in (200, resultJSON("IMG_0001.HEIC", "already_uploaded")) }
        let session = Session(client: client(server), store: FakeTokenStore())
        await session.begin(with: try decodeTokens(access: "a", refresh: "r"))

        let result = try await session.uploadPhoto(file(), to: tripID) { _ in }

        #expect(result.outcome == .alreadyUploaded)
        #expect(result.photo?.status == "processing")
        let request = try #require(server.requests.first)
        #expect(request.httpMethod == "POST")
        #expect(request.url?.path() == uploadPath)
        #expect(bearer(request) == "Bearer a")
        let type = try #require(request.value(forHTTPHeaderField: "Content-Type"))
        #expect(type.hasPrefix("multipart/form-data; boundary="))
        let sent = String(decoding: request.httpBody ?? Data(), as: UTF8.self)
        #expect(sent.contains("name=\"files\"; filename=\"IMG_0001.HEIC\""))
        #expect(sent.contains("bytes-IMG_0001.HEIC"))
    }

    @Test func expiredTokenIsRefreshedAndTheUploadSentAgain() async throws {
        let server = FakeServer { request in
            switch request.url?.path() {
            case "/api/v1/auth/refresh":
                return (200, tokensJSON(access: "a2", refresh: "r2"))
            default:
                return bearer(request) == "Bearer a2" ? (200, resultJSON("IMG_0001.HEIC")) : (401, nil)
            }
        }
        let session = Session(client: client(server), store: FakeTokenStore())
        await session.begin(with: try decodeTokens(access: "a", refresh: "r"))

        let result = try await session.uploadPhoto(file(), to: tripID) { _ in }

        #expect(result.outcome == .accepted)
        #expect(server.count("POST", uploadPath) == 2)
    }

    @Test func refusedUploadKeepsTheServersReason() async throws {
        let server = FakeServer { _ in (404, ["detail": "Trip not found"]) }
        let session = Session(client: client(server), store: FakeTokenStore())
        await session.begin(with: try decodeTokens(access: "a", refresh: "r"))

        await #expect(throws: APIError.notFound("Trip not found")) {
            _ = try await session.uploadPhoto(file(), to: tripID) { _ in }
        }
    }
}

// MARK: - The queue

/// Answers uploads from a closure and records how many ran at once.
final class FakeUploader: PhotoUploading, @unchecked Sendable {
    typealias Handler = @Sendable (PhotoFile, Int, @escaping @Sendable (Double) -> Void) async throws
        -> PhotoUploadResult

    private let lock = NSLock()
    private let handler: Handler
    private var running = 0
    private var calls: [String: Int] = [:]
    private(set) var mostAtOnce = 0

    init(_ handler: @escaping Handler) { self.handler = handler }

    func attempts(_ filename: String) -> Int { lock.withLock { calls[filename, default: 0] } }

    func uploadPhoto(
        _ file: PhotoFile, to _: UUID, progress: @escaping @Sendable (Double) -> Void
    ) async throws -> PhotoUploadResult {
        let attempt = lock.withLock {
            running += 1
            mostAtOnce = max(mostAtOnce, running)
            calls[file.filename, default: 0] += 1
            return calls[file.filename]!
        }
        defer { lock.withLock { running -= 1 } }
        return try await handler(file, attempt, progress)
    }
}

/// Library files named after the asset id.
struct FakeSource: PhotoSourcing {
    func file(for asset: LibraryAsset) async throws -> PhotoFile { file(asset.id) }

    private func file(_ name: String) -> PhotoFile {
        PhotoFile(filename: name, contentType: "image/jpeg", data: Data(name.utf8))
    }
}

private func result(_ name: String, _ outcome: PhotoUploadResult.Outcome = .accepted, error: String? = nil)
    -> PhotoUploadResult
{
    PhotoUploadResult(
        filename: name, outcome: outcome,
        photo: outcome == .rejected ? nil : UploadedPhoto(id: UUID(), status: "processing"),
        error: error
    )
}

private func assets(_ ids: String...) -> [LibraryAsset] {
    ids.map { LibraryAsset(id: $0, createdAt: nil) }
}

actor Delays {
    private(set) var waited: [Int] = []
    func wait(_ attempt: Int) { waited.append(attempt) }
}

@MainActor
@Suite("Upload queue")
struct UploadQueueTests {
    private func queue(_ uploader: FakeUploader, delays: Delays = Delays()) -> UploadQueue {
        UploadQueue(
            tripID: tripID, uploader: uploader, source: FakeSource(),
            retryDelay: { await delays.wait($0) }
        )
    }

    @Test func uploadsEveryPhotoAtMostThreeAtATime() async {
        let uploader = FakeUploader { file, _, _ in
            try await Task.sleep(for: .milliseconds(20))
            return result(file.filename)
        }
        let queue = queue(uploader)

        queue.add(assets("1", "2", "3", "4", "5", "6", "7"))
        await queue.waitUntilIdle()

        #expect(queue.items.map(\.state) == Array(repeating: .uploaded(alreadyThere: false), count: 7))
        #expect(uploader.mostAtOnce == 3)
        #expect(queue.uploadedCount == 7)
        #expect(queue.progress == 1)
    }

    @Test func alreadyUploadedCountsAsUploaded() async {
        let queue = queue(FakeUploader { file, _, _ in result(file.filename, .alreadyUploaded) })

        queue.add(assets("1"))
        await queue.waitUntilIdle()

        #expect(queue.items.first?.state == .uploaded(alreadyThere: true))
        #expect(queue.uploadedCount == 1)
    }

    @Test func rejectedPhotoShowsWhyAndIsNotRetried() async {
        let uploader = FakeUploader { file, _, _ in
            result(file.filename, .rejected, error: "Not a JPEG, PNG or HEIC photo")
        }
        let queue = queue(uploader)

        queue.add(assets("raw"))
        await queue.waitUntilIdle()

        #expect(queue.items.first?.state == .rejected("Not a JPEG, PNG or HEIC photo"))
        #expect(uploader.attempts("raw") == 1)
        #expect(queue.rejectedCount == 1)
    }

    @Test func connectionTroubleIsRetriedWithWaitsBetween() async {
        let delays = Delays()
        let uploader = FakeUploader { file, attempt, _ in
            if attempt < 3 { throw APIError.transport("offline") }
            return result(file.filename)
        }
        let queue = queue(uploader, delays: delays)

        queue.add(assets("1"))
        await queue.waitUntilIdle()

        #expect(queue.items.first?.state == .uploaded(alreadyThere: false))
        #expect(uploader.attempts("1") == 3)
        #expect(await delays.waited == [1, 2])
    }

    @Test func givesUpAfterThreeTriesAndCanBeRetried() async {
        let healthy = LockedFlag()
        let uploader = FakeUploader { file, _, _ in
            if !healthy.value { throw APIError.server(500) }
            return result(file.filename)
        }
        let queue = queue(uploader)

        queue.add(assets("1", "2"))
        await queue.waitUntilIdle()
        #expect(queue.items.map(\.state) == [
            .failed("Something went wrong (500). Try again."),
            .failed("Something went wrong (500). Try again."),
        ])
        #expect(uploader.attempts("1") == 3)
        #expect(queue.failedCount == 2)

        healthy.value = true
        queue.retryFailed()
        await queue.waitUntilIdle()

        #expect(queue.uploadedCount == 2)
        #expect(queue.failedCount == 0)
    }

    @Test(arguments: [
        (APIError.notFound("Trip not found"), "Trip not found"),
        (APIError.unauthorized, "Please sign in again."),
        (APIError.invalid("Send at least one photo"), "Send at least one photo"),
    ])
    func refusalsAreNotRetried(_ error: APIError, _ message: String) async {
        let uploader = FakeUploader { _, _, _ in throw error }
        let queue = queue(uploader)

        queue.add(assets("1"))
        await queue.waitUntilIdle()

        #expect(queue.items.first?.state == .failed(message))
        #expect(uploader.attempts("1") == 1)
    }

    @Test func storageOutageSaysSo() async {
        let queue = queue(FakeUploader { _, _, _ in throw APIError.unavailable })

        queue.add(assets("1"))
        await queue.waitUntilIdle()

        #expect(queue.items.first?.state == .failed("Dump can't store photos right now. Try again soon."))
    }

    @Test func signingOutStopsTheUpload() async {
        let uploader = FakeUploader { _, _, _ in throw CancellationError() }
        let queue = queue(uploader)

        queue.add(assets("1"))
        await queue.waitUntilIdle()

        #expect(queue.items.first?.state == .failed("Upload stopped."))
        #expect(uploader.attempts("1") == 1)
    }

    @Test func addingTheSamePhotoTwiceUploadsItOnce() async {
        let uploader = FakeUploader { file, _, _ in result(file.filename) }
        let queue = queue(uploader)

        queue.add(assets("1", "1"))
        queue.add(assets("1"))
        await queue.waitUntilIdle()

        #expect(queue.items.count == 1)
        #expect(uploader.attempts("1") == 1)
    }

    @Test func showsProgressWhileSending() async {
        let gate = Gate()
        let uploader = FakeUploader { file, _, progress in
            progress(0.5)
            await gate.wait()
            return result(file.filename)
        }
        let queue = queue(uploader)

        queue.add(assets("1", "2"))
        while queue.items.map(\.state) != [.uploading(0.5), .uploading(0.5)] {
            try? await Task.sleep(for: .milliseconds(5))
        }
        #expect(queue.progress == 0.5)
        #expect(queue.isRunning)

        await gate.open()
        await queue.waitUntilIdle()
        #expect(!queue.isRunning)
    }

    @Test func lateProgressDoesNotUndoAFinishedPhoto() async {
        let uploader = FakeUploader { file, _, progress in
            Task.detached {
                try? await Task.sleep(for: .milliseconds(20))
                progress(0.9)
            }
            return result(file.filename)
        }
        let queue = queue(uploader)

        queue.add(assets("1"))
        await queue.waitUntilIdle()
        try? await Task.sleep(for: .milliseconds(60))

        #expect(queue.items.first?.state == .uploaded(alreadyThere: false))
    }
}

final class LockedFlag: @unchecked Sendable {
    private let lock = NSLock()
    private var stored = false
    var value: Bool {
        get { lock.withLock { stored } }
        set { lock.withLock { stored = newValue } }
    }
}

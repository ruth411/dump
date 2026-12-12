import Foundation

/// A photo's bytes as they leave the library (TASK-10).
struct PhotoFile: Sendable {
    let filename: String
    let contentType: String
    let data: Data
}

/// The server's answer for one uploaded file (TASK-6).
struct PhotoUploadResult: Decodable, Equatable, Sendable {
    enum Outcome: String, Decodable, Sendable {
        case accepted
        /// The same bytes from this person were already in the album.
        case alreadyUploaded = "already_uploaded"
        case rejected
    }

    let filename: String
    let outcome: Outcome
    let photo: UploadedPhoto?
    let error: String?
}

struct UploadedPhoto: Decodable, Equatable, Sendable {
    let id: UUID
    let status: String
}

private struct PhotoUploadResponse: Decodable {
    let results: [PhotoUploadResult]
}

/// Sends one photo to an album. The session in the app; a fake in tests.
protocol PhotoUploading: Sendable {
    func uploadPhoto(
        _ file: PhotoFile, to tripID: UUID, progress: @escaping @Sendable (Double) -> Void
    ) async throws -> PhotoUploadResult
}

/// Reads a library photo's original bytes. PhotoKit in the app.
protocol PhotoSourcing: Sendable {
    func file(for asset: LibraryAsset) async throws -> PhotoFile
}

extension Session: PhotoUploading {
    /// One photo per request, so each has its own progress and retry.
    func uploadPhoto(
        _ file: PhotoFile, to tripID: UUID, progress: @escaping @Sendable (Double) -> Void
    ) async throws -> PhotoUploadResult {
        try await uploadPhoto(file, to: tripID, expectedGeneration: nil, progress: progress)
    }

    /// Refused with `CancellationError` unless sign-in `expectedGeneration`
    /// is still current, so photos chosen by one person are never sent as
    /// the next (TASK-86).
    func uploadPhoto(
        _ file: PhotoFile, to tripID: UUID, expectedGeneration: Int?,
        progress: @escaping @Sendable (Double) -> Void
    ) async throws -> PhotoUploadResult {
        var form = MultipartForm()
        form.addFile(field: "files", filename: file.filename, contentType: file.contentType, data: file.data)
        let reply: PhotoUploadResponse = try await withAccessToken(
            expectedGeneration: expectedGeneration
        ) { client, token in
            try await client.upload(
                "/api/v1/trips/\(tripID.uuidString)/photos",
                form: form, accessToken: token, progress: progress
            )
        }
        guard let result = reply.results.first else {
            throw APIError.transport("Unexpected reply: no result")
        }
        return result
    }
}

/// Uploads only as the sign-in that was current when it was made (TASK-86).
struct SignInBoundUploader: PhotoUploading {
    let session: Session
    let generation: Int

    func uploadPhoto(
        _ file: PhotoFile, to tripID: UUID, progress: @escaping @Sendable (Double) -> Void
    ) async throws -> PhotoUploadResult {
        try await session.uploadPhoto(file, to: tripID, expectedGeneration: generation, progress: progress)
    }
}

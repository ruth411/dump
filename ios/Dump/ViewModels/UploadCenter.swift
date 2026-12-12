import Foundation
import Observation

/// Keeps each album's upload queue alive while the person moves around the
/// app, so leaving the album screen doesn't stop its uploads (TASK-37).
///
/// Each queue uploads only as the sign-in that made it. Signing out stops
/// them all at once (TASK-86).
@MainActor
@Observable
final class UploadCenter {
    private var queues: [UUID: UploadQueue] = [:]
    private let session: Session
    private let source: PhotoSourcing
    private let retryDelay: @Sendable (Int) async -> Void

    init(
        session: Session,
        source: PhotoSourcing,
        retryDelay: @escaping @Sendable (Int) async -> Void = UploadQueue.defaultRetryDelay
    ) {
        self.session = session
        self.source = source
        self.retryDelay = retryDelay
    }

    func queue(for albumID: UUID) -> UploadQueue {
        if let queue = queues[albumID] { return queue }
        let uploader = SignInBoundUploader(session: session, generation: session.currentGeneration)
        let queue = UploadQueue(tripID: albumID, uploader: uploader, source: source, retryDelay: retryDelay)
        queues[albumID] = queue
        return queue
    }

    /// Nil until photos were added to this album since launch.
    func existingQueue(for albumID: UUID) -> UploadQueue? {
        queues[albumID]
    }

    /// As sign-out starts: stop every upload; the next person starts with none.
    func removeAll() {
        queues.values.forEach { $0.stop() }
        queues = [:]
    }
}

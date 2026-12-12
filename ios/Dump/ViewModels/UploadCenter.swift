import Foundation
import Observation

/// Keeps each album's upload queue alive while the person moves around the
/// app, so leaving the album screen doesn't stop its uploads (TASK-37).
@MainActor
@Observable
final class UploadCenter {
    private var queues: [UUID: UploadQueue] = [:]
    private let uploader: PhotoUploading
    private let source: PhotoSourcing

    init(uploader: PhotoUploading, source: PhotoSourcing) {
        self.uploader = uploader
        self.source = source
    }

    func queue(for albumID: UUID) -> UploadQueue {
        if let queue = queues[albumID] { return queue }
        let queue = UploadQueue(tripID: albumID, uploader: uploader, source: source)
        queues[albumID] = queue
        return queue
    }

    /// Nil until photos were added to this album since launch.
    func existingQueue(for albumID: UUID) -> UploadQueue? {
        queues[albumID]
    }

    /// On sign-out: the next person starts with no queues.
    func removeAll() {
        queues = [:]
    }
}

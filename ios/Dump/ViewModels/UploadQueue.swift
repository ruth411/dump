import Foundation
import Observation

/// Sends chosen photos to an album, three at a time, with progress (TASK-10).
///
/// Each photo is read from the library only when its turn comes. Connection
/// and server trouble is retried (three tries in all, waiting longer each
/// time); refusals are not. Failed photos can be retried together.
/// Uploads run while the app is open; the queue isn't kept across launches.
@MainActor
@Observable
final class UploadQueue {
    struct Item: Identifiable, Equatable {
        let asset: LibraryAsset
        var state: State
        var id: String { asset.id }
    }

    enum State: Equatable {
        case waiting
        /// Share of the file sent, 0...1.
        case uploading(Double)
        /// In the album; `alreadyThere` if this person had uploaded it before.
        case uploaded(alreadyThere: Bool)
        /// The server won't take this file (e.g. not a JPEG, PNG or HEIC).
        case rejected(String)
        /// Gave up for now; `retryFailed()` tries again.
        case failed(String)

        var isFinished: Bool {
            switch self {
            case .waiting, .uploading: false
            case .uploaded, .rejected, .failed: true
            }
        }
    }

    static let maxConcurrent = 3
    static let maxAttempts = 3

    let tripID: UUID
    private(set) var items: [Item] = []
    private let uploader: PhotoUploading
    private let source: PhotoSourcing
    private let retryDelay: @Sendable (Int) async -> Void
    private var running = 0
    private var idleWaiters: [CheckedContinuation<Void, Never>] = []

    /// `retryDelay(n)` waits after the n-th failed try (2 s, then 4 s, by default).
    init(
        tripID: UUID,
        uploader: PhotoUploading,
        source: PhotoSourcing,
        retryDelay: @escaping @Sendable (Int) async -> Void = { attempt in
            try? await Task.sleep(for: .seconds(1 << attempt))
        }
    ) {
        self.tripID = tripID
        self.uploader = uploader
        self.source = source
        self.retryDelay = retryDelay
    }

    var uploadedCount: Int { count { if case .uploaded = $0 { true } else { false } } }
    var rejectedCount: Int { count { if case .rejected = $0 { true } else { false } } }
    var failedCount: Int { count { if case .failed = $0 { true } else { false } } }
    var isRunning: Bool { items.contains { !$0.state.isFinished } }

    /// The whole queue's progress, 0...1: finished photos count fully.
    var progress: Double {
        guard !items.isEmpty else { return 0 }
        let done = items.reduce(0.0) { total, item in
            switch item.state {
            case .waiting: total
            case let .uploading(share): total + share
            case .uploaded, .rejected, .failed: total + 1
            }
        }
        return done / Double(items.count)
    }

    /// Queues photos; ones already in the queue are skipped.
    func add(_ assets: [LibraryAsset]) {
        var known = Set(items.map(\.id))
        for asset in assets where known.insert(asset.id).inserted {
            items.append(Item(asset: asset, state: .waiting))
        }
        pump()
    }

    /// Puts every failed photo back in line.
    func retryFailed() {
        for index in items.indices {
            if case .failed = items[index].state { items[index].state = .waiting }
        }
        pump()
    }

    /// Returns once nothing is waiting or uploading.
    func waitUntilIdle() async {
        if !isRunning { return }
        await withCheckedContinuation { idleWaiters.append($0) }
    }

    private func count(_ matches: (State) -> Bool) -> Int {
        items.filter { matches($0.state) }.count
    }

    private func pump() {
        while running < Self.maxConcurrent,
              let next = items.firstIndex(where: { $0.state == .waiting }) {
            let asset = items[next].asset
            items[next].state = .uploading(0)
            running += 1
            Task {
                let state = await upload(asset)
                set(asset.id, state)
                running -= 1
                pump()
            }
        }
        if !isRunning {
            idleWaiters.forEach { $0.resume() }
            idleWaiters = []
        }
    }

    private func upload(_ asset: LibraryAsset) async -> State {
        var attempt = 1
        while true {
            do {
                let file = try await source.file(for: asset)
                let id = asset.id
                let result = try await uploader.uploadPhoto(file, to: tripID) { share in
                    Task { @MainActor [weak self] in self?.report(id, share) }
                }
                switch result.outcome {
                case .accepted: return .uploaded(alreadyThere: false)
                case .alreadyUploaded: return .uploaded(alreadyThere: true)
                case .rejected: return .rejected(result.error ?? "Dump didn't accept this photo.")
                }
            } catch is CancellationError {
                return .failed("Upload stopped.")
            } catch {
                guard Self.isWorthRetrying(error), attempt < Self.maxAttempts else {
                    return .failed(Self.message(for: error))
                }
                await retryDelay(attempt)
                attempt += 1
                set(asset.id, .uploading(0))
            }
        }
    }

    private func report(_ id: String, _ share: Double) {
        // A late report must not undo a photo that has finished.
        guard let index = items.firstIndex(where: { $0.id == id }),
              case .uploading = items[index].state
        else { return }
        items[index].state = .uploading(share)
    }

    private func set(_ id: String, _ state: State) {
        guard let index = items.firstIndex(where: { $0.id == id }) else { return }
        items[index].state = state
    }

    /// Trouble that may pass: no connection, the server or its storage down,
    /// or a photo iCloud couldn't hand over yet.
    private static func isWorthRetrying(_ error: Error) -> Bool {
        switch error {
        case APIError.transport, APIError.unavailable: true
        case let APIError.server(code): code >= 500
        case is PhotoSourceError: true
        default: false
        }
    }

    private static func message(for error: Error) -> String {
        switch error {
        case APIError.unavailable: "Dump can't store photos right now. Try again soon."
        case let error as APIError: error.message
        case let error as PhotoSourceError: error.message
        default: "Couldn't upload this photo."
        }
    }
}

/// Reading a photo out of the library failed.
enum PhotoSourceError: Error, Equatable {
    /// Gone from the library, or iCloud couldn't download it.
    case unavailable

    var message: String { "Couldn't read this photo from your library." }
}
